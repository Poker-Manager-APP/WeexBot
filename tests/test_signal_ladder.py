"""The signal ladder: enters long or short when the fast signals agree, sizes target and re-entries by volatility,
keeps the target and the re-entries on the exchange as resting orders. Run:  python tests/test_signal_ladder.py"""
import os
import json
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import core
from tb.exchange import PaperExchange

SYM = "BTC/USDT:USDT"
NAMES = ["Trend, 5 min", "Trend, 15 min", "MACD, 15 min", "Breakout, 15 min", "RSI, 15 min", "Bollinger, 15 min", "Trend, 1 h"]


class Feed:
    def __init__(self):
        self.t, self.px = 1_800_000_000, 60000.0

    def now(self):
        return self.t

    def closed_candles(self, symbol, tf, limit=300):
        return []

    def last_price(self, symbol):
        return self.px

    def contract_size(self, symbol):
        return 0.0001

    def top_markets(self, n=10):
        return [{"symbol": f"{c}/USDT:USDT", "coin": c, "volume": v, "last": self.px, "change": 0.0} for c, v in (("BTC", 9e9), ("ETH", 5e9), ("SOL", 2e9))][:n]


def make(mode="paper", trade=True, votes=(5, 0), unit=0.0015, **over):
    rule = {"name": "Signal ladder BTC", "kind": "signal_ladder", "trade": trade, "refresh_seconds": 0,
            **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"], "risk_pct": 0.2,
            "dca_one": False, "dca_candle": False, **over}                   # these checks count every DCA order resting; one at a time (the default) is in test_dca_one.py
    cfg = core.validate(core.merge(core.DEFAULTS, {"mode": mode, "account": {"base_stake_usdt": 1000.0}, "fees": {"taker": 0.00055, "maker": 0.00018},
                                                   "guard": {"goal_multiple": 50.0}, "strategies": [rule]}))
    feed = Feed()
    ex = PaperExchange(feed, start_usdt=1000.0, fee=0.00055, slip=0.0002, maker=0.00018, name="WEEX", can_bank=False)
    alerts = []
    bot = core.Bot(cfg, ex, os.path.join(tempfile.mkdtemp(), "s.json"), notify=lambda k, m: alerts.append((k, m)), clock=feed.now)
    sig = {"votes": votes, "unit": unit, "fresh": True}

    def fast(sym, now):
        up, dn = sig["votes"]
        rows = [(n, 1 if i < up else (-1 if i < up + dn else 0)) for i, n in enumerate(NAMES)]
        return {"rows": rows, "up": up, "down": dn, "unit": sig["unit"], "fresh": sig["fresh"]}
    bot._fast = fast
    return bot, ex, feed, alerts, sig


def step(bot, feed, px=None, minutes=1):
    if px is not None:
        feed.px = px
    feed.t += 60 * minutes
    bot.step()


def row(bot):
    return bot.status["strategies"][0]


ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


# ---- 1. long ladder: entry, resting orders, a re-entry fills, the target follows the average, the target fills
bot, ex, feed, alerts, sig = make()
step(bot, feed)
lad, p = row(bot)["lad"], ex.snapshot().positions[0]
check("5 of 7 up: a long ladder starts with a market entry of one fifth of the ladder", lad and lad["dir"] == 1 and lad["live"] and p.side == "long"
      and abs(p.notional - 400) < 6 and abs(lad["budget"] - 200) < 1e-6 and lad["L"] == 10, str(p))
check("target and spacing come from the volatility unit: 4 x 0.15% = 0.6% each", abs(lad["tpf"] - 0.006) < 1e-9 and abs(lad["stepf"] - 0.006) < 1e-9
      and [round(x, 2) for x in lad["levels"]] == [round(60000 * (1 - 0.006 * k), 2) for k in (1, 2, 3, 4)])
step(bot, feed)
pos = ex.s["positions"][f"{SYM}|long"]
check("the target order rests on the exchange 0.6% above the average price", abs(pos["tp"] / pos["entry"] - 1.006) < 1e-9)
check("all four re-entries rest on the exchange as limit orders at their prices", sorted(round(o["price"], 2) for o in ex.s["limits"]) == sorted(round(x, 2) for x in lad["levels"])
      and all(o["side"] == "long" for o in ex.s["limits"]))
w0 = ex.s["wallet"]
step(bot, feed, 60000 * (1 - 0.0065))                  # through the first re-entry price
p = ex.snapshot().positions[0]
check("price reaches the first re-entry: the exchange fills it at its own price, at the maker fee",
      abs(p.notional - 800) < 10 and ex.s.get("fills") == 1 and abs((w0 - ex.s["wallet"]) - 400 * 0.00018) < 0.01, f"{p.notional:.1f} {w0 - ex.s['wallet']:.4f}")
step(bot, feed)
pos, lad = ex.s["positions"][f"{SYM}|long"], row(bot)["lad"]
check("the bot moves the target to 0.6% above the new average and keeps the other three re-entries resting", abs(pos["tp"] / pos["entry"] - 1.006) < 1e-9 and lad["rungs"] == 2
      and len(ex.s["limits"]) == 3 and abs(lad["avg"] - pos["entry"]) < 1e-6 and min(o["price"] for o in ex.s["limits"]) < 59000)
check("an alert says the re-entry filled", any("DCA order 1/4 filled" in m for k, m in alerts))
tp = pos["tp"]
step(bot, feed, tp * 1.0005)
check("price reaches the target: the exchange fills the target order and the position is gone", not ex.snapshot().positions and ex.s.get("tps") == 1)
ls = row(bot)["lstat"]
check("the ladder is booked as won at the target, on the money set aside", row(bot)["lad"] is None and ls["n"] == 1 and ls["won"] == 1 and ls["sale"] == 1
      and 0.015 < ls["recent"][0]["result"] < 0.03 and ls["recent"][0]["how"] == "target", str(ls["recent"]))
check("re-entries that never filled are cancelled, so they cannot open a new position later", ex.s["limits"] == [])
check("the account gained what the ladder booked (within fees and rounding)", abs((ex.snapshot().equity - 1000) - ls["recent"][0]["usdt"]) < 0.6, f"{ex.snapshot().equity - 1000:.3f} vs {ls['recent'][0]['usdt']:.3f}")

# ---- 2. short ladder
bot, ex, feed, alerts, sig = make(votes=(0, 6))
step(bot, feed)
step(bot, feed)
p, pos, lad = ex.snapshot().positions[0], ex.s["positions"][f"{SYM}|short"], row(bot)["lad"]
check("6 of 7 down: a short ladder starts; target below, re-entries above", lad["dir"] == -1 and p.side == "short" and pos["tp"] < pos["entry"]
      and all(o["side"] == "short" and o["price"] > 60000 for o in ex.s["limits"]) and len(ex.s["limits"]) == 4)
step(bot, feed, 60000 * 1.0125)                         # through two re-entry prices at once
step(bot, feed)
pos, lad = ex.s["positions"][f"{SYM}|short"], row(bot)["lad"]
check("two re-entries fill on a jump: the bot counts both and keeps two resting", lad["rungs"] == 3 and len(ex.s["limits"]) == 2 and abs(pos["tp"] / pos["entry"] - 0.994) < 1e-9
      and abs(pos["contracts"] * 0.0001 * pos["entry"] - 1200) < 15)
step(bot, feed, pos["tp"] * 0.9995)
ls = row(bot)["lstat"]
check("short ladder reaches its target and is booked as won", ls["n"] == 1 and ls["won"] == 1 and ls["recent"][0]["dir"] == -1 and ls["recent"][0]["result"] > 0.03 and not ex.snapshot().positions
      and ex.s["limits"] == [] and abs((ex.snapshot().equity - 1000) - ls["recent"][0]["usdt"]) < 0.8, str(ls["recent"]))

# ---- 3. when it does not enter
bot, ex, feed, alerts, sig = make(votes=(4, 1))
step(bot, feed)
check("4 of 7 is not enough when 5 are asked for; the card shows the count", row(bot)["lad"] is None and not ex.snapshot().positions and row(bot)["fastsig"]["up"] == 4 and row(bot)["fastsig"]["down"] == 1)
bot, ex, feed, alerts, sig = make(votes=(0, 7), long_only=True)
step(bot, feed)
check("long only: signals pointing down open nothing", row(bot)["lad"] is None and not ex.snapshot().positions)
bot, ex, feed, alerts, sig = make()
sig["fresh"] = False
step(bot, feed)
check("stale candles: no entry", row(bot)["lad"] is None)
sig["fresh"] = True
step(bot, feed)
check("fresh again: it enters", row(bot)["lad"] is not None)

# ---- 4. volatility sizing
bot, ex, feed, alerts, sig = make(unit=0.004, vol_target=3.0, vol_step=5.0, ladder_adds=2)
step(bot, feed)
lad = row(bot)["lad"]
check("a jumpier coin gets a wider target and wider spacing: 3 x 0.4% and 5 x 0.4%", abs(lad["tpf"] - 0.012) < 1e-9 and abs(lad["stepf"] - 0.02) < 1e-9 and len(lad["levels"]) == 2)
bot, ex, feed, alerts, sig = make(unit=0.0001)
step(bot, feed)
check("target and spacing never go under 0.2%, however quiet the coin", row(bot)["lad"]["tpf"] == 0.002 and row(bot)["lad"]["stepf"] == 0.002)

# ---- 5. liquidation
bot, ex, feed, alerts, sig = make(ladder_adds=1)
step(bot, feed)
step(bot, feed)
step(bot, feed, 60000 * 0.985)                           # second entry fills
step(bot, feed)
avg = ex.s["positions"][f"{SYM}|long"]["entry"]
step(bot, feed, avg * 0.90)                              # 10% under the average at 10x
ls = row(bot)["lstat"]
check("a 10% fall against a 10x ladder: liquidated, and the whole ladder's money is the loss", ls["liq"] == 1 and ls["won"] == 0 and abs(ls["recent"][0]["result"] + 1.0) < 0.02
      and not ex.snapshot().positions and ex.s["liquidations"] == 1 and abs(ex.snapshot().equity - 800) < 3, f"{ls['recent']} {ex.snapshot().equity:.1f}")
check("the liquidation is alerted", any("closed (liquidation)" in m for k, m in alerts))
t_end = ls["recent"][0]["t1"]
step(bot, feed, minutes=2)
w = row(bot)["wait"]
check("same-direction wait: two minutes after a long closed, no new long starts although the signals still agree", row(bot)["lad"] is None and not ex.snapshot().positions
      and w and w["dir"] == 1 and abs(w["until"] - (t_end + 3600)) < 1e-6, str(w))
step(bot, feed, minutes=56)
check("same-direction wait: still nothing after 58 minutes", row(bot)["lad"] is None and not ex.snapshot().positions)
step(bot, feed, minutes=3)
check("same-direction wait: after the 60 minutes set, the next long starts", row(bot)["lad"] is not None and row(bot)["lad"]["dir"] == 1 and row(bot)["lad"]["t0"] >= t_end + 3600
      and len(ex.snapshot().positions) == 1 and row(bot)["wait"] is None)
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
sig["votes"] = (0, 0)
step(bot, feed, row(bot)["lad"]["tp"] * 1.0005)                 # the long reaches its target
step(bot, feed, minutes=1)
sig["votes"] = (0, 5)
step(bot, feed, minutes=1)
check("same-direction wait: the other direction can start right away", row(bot)["lad"] is not None and row(bot)["lad"]["dir"] == -1
      and [p.side for p in ex.snapshot().positions] == ["short"], str(row(bot)["lad"] and row(bot)["lad"]["dir"]))
bot, ex, feed, alerts, sig = make(same_dir_wait=0)
step(bot, feed)
step(bot, feed)
step(bot, feed, row(bot)["lad"]["tp"] * 1.0005)
step(bot, feed, minutes=1)
step(bot, feed, minutes=1)
check("same-direction wait set to 0: the next ladder the same way starts at once, as before", row(bot)["lad"] is not None and row(bot)["lad"]["dir"] == 1
      and len(ex.snapshot().positions) == 1 and row(bot)["lstat"]["n"] == 1)
r = bot.command("strategy_set", {"id": bot.S["strategies"][0]["id"], "fields": {"same_dir_wait": 90}})
check("the wait can be changed while a ladder runs, without touching the ladder", r["ok"] and "scoreboard" not in r["msg"] and row(bot)["lad"] is not None and len(ex.snapshot().positions) == 1, r["msg"])

# ---- 6. watch only: same ladder on the bot's own books, no orders
bot, ex, feed, alerts, sig = make(trade=False)
step(bot, feed)
step(bot, feed, 60000 * (1 - 0.0065))
lad = row(bot)["lad"]
check("watch only: the ladder and its re-entry are booked without any order", lad["rungs"] == 2 and lad["live"] is False and ex.s["orders"] == 0 and not ex.snapshot().positions and ex.s["limits"] == [])
step(bot, feed, lad["tp"] * 1.0005)
ls = row(bot)["lstat"]
check("watch only: scored the same way as a trading ladder", ls["n"] == 1 and ls["won"] == 1 and 0.015 < ls["recent"][0]["result"] < 0.03 and ls["recent"][0]["live"] is False
      and ex.snapshot().equity == 1000.0, str(ls["recent"]))

# ---- 7. time limit, pause, dry run
bot, ex, feed, alerts, sig = make(ladder_hours=1)
step(bot, feed)
step(bot, feed)
sig["votes"] = (0, 0)
step(bot, feed, 59900, minutes=61)
ls = row(bot)["lstat"]
check("time limit: the position is closed at the market price and every resting order is cancelled", ls["time"] == 1 and not ex.snapshot().positions and ex.s["limits"] == [] and ls["recent"][0]["result"] < 0)
bot, ex, feed, alerts, sig = make()
step(bot, feed)
bot.command("pause", {})
step(bot, feed)
check("paused: the target and re-entry orders are placed and stay on the exchange", len(ex.s["limits"]) == 4 and "tp" in ex.s["positions"][f"{SYM}|long"])
bot, ex, feed, alerts, sig = make(mode="dry_run")
step(bot, feed)
check("dry run: the ladder is scored, nothing is sent", row(bot)["lad"] is not None and row(bot)["lad"]["live"] is False and ex.s["orders"] == 0)

# ---- 8. size cap and the top-10 button
bot, ex, feed, alerts, sig = make(risk_pct=0.2)
bot.S["guard"]["max_account_leverage"] = 1.0
step(bot, feed)
check("a ladder that does not fit under the account cap is not started, and the card says why", row(bot)["lad"] is None and ex.s["orders"] == 0
      and "does not fit under the max total position size" in (row(bot)["block"] or "") and any("does not fit under the max total position size" in m for k, m in alerts))
r = bot.command("strategy_add", {"fields": {"kind": "signal_ladder", "risk_pct": 0.3, "exchange_leverage": 10}})
check("a ladder bigger than the per-position cap is refused when saved", r["ok"] is False and "whole trade" in r["msg"], r["msg"])
r = bot.command("strategy_add", {"fields": {"kind": "signal_ladder", "fast_agree": 2}})
check("fewer than 3 agreeing signals is refused", r["ok"] is False and "3 to 7" in r["msg"], r["msg"])

# ---- 9. the real signal reading on synthetic candles
class CandleFeed(Feed):
    def __init__(self, closes15):
        super().__init__()
        self.c15 = closes15
        self.end = 1_800_000_000 + len(closes15) * 900          # the moment the last candle closed
        self.t = self.end + 30

    def closed_candles(self, symbol, tf, limit=300):
        if tf == "15m":
            return [((self.end - (len(self.c15) - k) * 900) * 1000, p, 10.0) for k, p in enumerate(self.c15)][-limit:]
        if tf == "5m":
            pts = [p for a, b in zip(self.c15, self.c15[1:]) for p in (a + (b - a) / 3, a + 2 * (b - a) / 3, b)]
            return [((self.end - (len(pts) - k) * 300) * 1000, p, 10.0) for k, p in enumerate(pts)][-limit:]
        if tf == "1h":
            pts = self.c15[3::4]
            return [((self.end - (len(pts) - k) * 3600) * 1000, p, 10.0) for k, p in enumerate(pts)][-limit:]
        return []

up = [60000 * (1 + 0.0004 * k) + (30 if k % 2 else -30) for k in range(300)]
cfg = core.validate(core.merge(core.DEFAULTS, {"mode": "paper", "strategies": [{"kind": "signal_ladder", "risk_pct": 0.2, **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"]}]}))
f2 = CandleFeed(up)
b2 = core.Bot(cfg, PaperExchange(f2, start_usdt=1000.0), None, clock=f2.now)
fs = b2._fast(SYM, f2.now())
check("the seven fast signals are read from 5-minute, 15-minute and 1-hour candles", [n for n, _ in fs["rows"]] == NAMES and all(v in (-1, 0, 1) for _, v in fs["rows"]) and fs["fresh"])
check("in a steady climb the three trend signals point up, and RSI (overbought) leans the other way", dict(fs["rows"])["Trend, 15 min"] == 1 and dict(fs["rows"])["Trend, 1 h"] == 1
      and dict(fs["rows"])["Trend, 5 min"] == 1 and fs["up"] >= 4 and dict(fs["rows"])["RSI, 15 min"] <= 0, str(fs["rows"]))
exp = sum(abs(b / a - 1) for a, b in zip(up[-97:], up[-96:])) / 96
check("the volatility unit is the average 15-minute move over the last 24 hours", abs(fs["unit"] - exp) < 1e-12 and 0.0005 < fs["unit"] < 0.003, f"{fs['unit']:.5f}")
f2.t += 3600
check("candles that stopped arriving are treated as stale", b2._fast(SYM, f2.now())["fresh"] is False)
check("too few candles: no reading yet", core.Bot(cfg, PaperExchange(CandleFeed(up[:50]), start_usdt=1000.0), None)._fast(SYM, 0) is None)

# ---- 10. review report used for monitoring
bot, ex, feed, alerts, sig = make()
step(bot, feed)
rep = bot.report()
check("the report holds the status, the full log, every rule's own state and the fees, and no keys", rep["equity"] > 0 and len(rep["events"]) >= 1 and rep["rules"][0]["state"]["lad"]["dir"] == 1
      and rep["fees"]["taker"] == 0.00055 and "key" not in str(rep).lower().replace("monkey", ""), str(list(rep)))

# ---- 11. several coins from the top-volume buttons, and the account cap
bot, ex, feed, alerts, sig = make(votes=(0, 0), risk_pct=0.1)
step(bot, feed)
rid = bot.S["strategies"][0]["id"]
bot.command("coin_rule", {"id": rid})
r1, r2 = bot.command("coin_on", {"symbol": "ETH/USDT:USDT"}), bot.command("coin_on", {"symbol": "SOL/USDT:USDT"})
kinds = [(x["symbol"], x["kind"], x["trade"], x["fast_agree"], x["risk_pct"]) for x in bot.S["strategies"]]
check("turning coins on from the list gives each its own signal ladder with the same settings", r1["ok"] and r2["ok"] and kinds ==
      [(f"{c}/USDT:USDT", "signal_ladder", True, 5, 0.1) for c in ("BTC", "ETH", "SOL")], f"{r1} {kinds}")
sig["votes"] = (5, 0)
step(bot, feed, minutes=1)
live = [bool(x["lad"] and x["lad"]["live"]) for x in bot.status["strategies"]]
check("three ladders of 1x the account each under a 2x cap: two trade, the third is not started because the first two's re-entries are counted",
      live == [True, True, False] and bot.status["strategies"][2]["lad"] is None and "does not fit" in (bot.status["strategies"][2]["block"] or "")
      and len(ex.snapshot().positions) == 2 and any("does not fit under the max total position size" in m for k, m in alerts), str(live))
step(bot, feed)
check("each trading ladder has its own target and four re-entries resting", len(ex.s["limits"]) == 8 and sorted(o["symbol"].split("/")[0] for o in ex.s["limits"]) == ["BTC"] * 4 + ["ETH"] * 4)

# ---- 12. a re-entry that fills only in part is topped up, not doubled
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
lad = row(bot)["lad"]
ex.s["limits"] = [o for o in ex.s["limits"] if abs(o["price"] - lad["levels"][0]) > 1e-6]      # the exchange filled a quarter of the first re-entry
ex._add(SYM, "long", int(100 / (lad["levels"][0] * 0.0001)), lad["levels"][0], 0.00018)
step(bot, feed)
first = [o for o in ex.s["limits"] if abs(o["price"] - row(bot)["lad"]["levels"][0]) < 1e-6]
check("a quarter-filled re-entry: the order goes back for the remaining three quarters only", len(ex.s["limits"]) == 4 and len(first) == 1
      and abs(first[0]["contracts"] * 0.0001 * first[0]["price"] - 300) < 10 and row(bot)["lad"]["rungs"] == 1, str(first))
total = ex.snapshot().positions[0].notional + sum(o["contracts"] * 0.0001 * o["price"] for o in ex.s["limits"])
check("position plus resting orders never add up to more than the ladder's planned size", total <= 2000 + 1, f"{total:.1f}")

# ---- 13. a rule switched off or deleted while its ladder is on the exchange
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
rid = bot.S["strategies"][0]["id"]
r = bot.command("strategy_set", {"id": rid, "fields": {"trade": False}})
step(bot, feed)
check("set to watch only mid-ladder: the running ladder keeps its orders and finishes on its own", r["ok"] and "finishes on its own" in r["msg"] and len(ex.s["limits"]) == 4
      and row(bot)["lad"]["live"] is True, r["msg"])
r = bot.command("strategy_set", {"id": rid, "fields": {"enabled": False}})
pos = ex.s["positions"][f"{SYM}|long"]
check("switched off mid-ladder: the re-entry orders come off, the position keeps its target order", r["ok"] and "DCA orders were cancelled" in r["msg"] and ex.s["limits"] == []
      and abs(pos["tp"] / pos["entry"] - 1.006) < 1e-9 and bot.st["strat"][rid]["lad"] is None, r["msg"])
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
r = bot.command("strategy_delete", {"id": bot.S["strategies"][0]["id"]})
check("deleted mid-ladder: same, nothing is left that could add to the position", r["ok"] and ex.s["limits"] == [] and "tp" in ex.s["positions"][f"{SYM}|long"], r["msg"])
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
r = bot.command("strategy_set", {"id": bot.S["strategies"][0]["id"], "fields": {"vol_target": 6.0}})
check("settings changed mid-ladder: the old ladder's re-entries come off before the rule starts over", r["ok"] and "DCA orders were cancelled" in r["msg"]
      and "stats start over" in r["msg"] and ex.s["limits"] == [], r["msg"])

# ---- 14. what each finished ladder records for a later review
bot, ex, feed, alerts, sig = make(trade=False)
step(bot, feed)
tp = row(bot)["lad"]["tp"]
sig["votes"] = (0, 0)
step(bot, feed, tp * 1.001)
rec = row(bot)["lstat"]["recent"][0]
check("a finished ladder keeps what it saw and where it traded: signals agreeing, unit, target and spacing, first price, average, exit, leverage",
      (rec["votes"], rec["unit"], rec["L"], rec["how"]) == (5, 0.0015, 10, "target") and abs(rec["tpf"] - 0.006) < 1e-9 and abs(rec["stepf"] - 0.006) < 1e-9
      and rec["first"] == 60000.0 and abs(rec["out"] - tp) < 1e-6 and abs(rec["avg"] - 60000.0) < 1e-6, str(rec))

# ---- 15. the standard starting point as the app fills it in: four coins fit under the default cap
bot, ex, feed, alerts, sig = make(votes=(0, 0), risk_pct=core.KIND_INFO["signal_ladder"]["presets"][0]["fields"]["risk_pct"])
feed.top_markets = lambda n=10: [{"symbol": f"{c}/USDT:USDT", "coin": c, "volume": 1e9, "last": feed.px, "change": 0.0} for c in ("BTC", "ETH", "SOL", "XRP")]
step(bot, feed)
for c in ("ETH", "SOL", "XRP"):
    bot.command("coin_on", {"symbol": f"{c}/USDT:USDT"})
sig["votes"] = (5, 0)
step(bot, feed)
step(bot, feed)
check("standard starting point (5% per ladder at 10x): four coins all trade under the 2x account cap, 16 re-entries resting",
      [x["lad"]["live"] for x in bot.status["strategies"]] == [True] * 4 and len(ex.snapshot().positions) == 4 and len(ex.s["limits"]) == 16
      and bot.S["guard"]["max_account_leverage"] == 2.0, str([x["lad"]["live"] for x in bot.status["strategies"]]))

# ---- 16. watch only -> trading while a ladder runs on the books only
bot, ex, feed, alerts, sig = make(trade=False)
step(bot, feed)
rid = bot.S["strategies"][0]["id"]
check("watch only: a ladder runs on the books, no orders", row(bot)["lad"]["live"] is False and ex.s["orders"] == 0)
r = bot.command("strategy_set", {"id": rid, "fields": {"trade": True}})
step(bot, feed)
check("switched to trading: the books-only ladder is dropped and the next agreeing signal sends orders", r["ok"] and "next signal places orders" in r["msg"]
      and row(bot)["lad"]["live"] is True and len(ex.snapshot().positions) == 1, r["msg"])
bot, ex, feed, alerts, sig = make(trade=False)
step(bot, feed)
bot.command("coin_rule", {"id": bot.S["strategies"][0]["id"]})
r = bot.command("coin_on", {"symbol": SYM})
step(bot, feed)
check("same when the coin is turned on from the list", r["ok"] and row(bot)["lad"]["live"] is True and len(ex.snapshot().positions) == 1, r["msg"])
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
r = bot.command("strategy_set", {"id": bot.S["strategies"][0]["id"], "fields": {"cooldown_minutes": 15}})
check("the wait between ladders can be changed mid-ladder without touching the running ladder", r["ok"] and "scoreboard" not in r["msg"] and row(bot)["lad"]["live"] is True
      and len(ex.s["limits"]) == 4, r["msg"])

# ---- 17. the app's data: where each position closes, and every open order of the pair
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
step(bot, feed)
ps = bot.status["positions"][0]
roles = [o["role"] for o in ps["orders"]]
tg = ps["orders"][0]
check("each position carries its open orders: the target first, then the four re-entries", roles == ["target"] + ["re-entry"] * 4 and bot.status["orders_error"] is None
      and bot.status["orders_at"] is not None and bot.status["other_orders"] == [], str(roles))
check("the target row is the closing limit order: a reduce-only sell for the whole long, 0.6% above the average", (tg["side"], tg["reduce"]) == ("sell", True)
      and abs(tg["price"] / ps["entry"] - 1.006) < 1e-9 and abs(tg["usdt"] - ps["notional"] * 1.006) < 1 and tg["trigger"] is None, str(tg))
check("the re-entry rows are buys below the price, at the ladder's levels, nearest first", [round(o["price"], 4) for o in ps["orders"][1:]] == [round(v, 4) for v in row(bot)["lad"]["levels"]]
      and all(o["side"] == "buy" and not o["reduce"] for o in ps["orders"][1:]))
step(bot, feed, row(bot)["lad"]["levels"][0] * 0.9995)
step(bot, feed, minutes=1)
ps = bot.status["positions"][0]
check("after a re-entry fills, the list follows: target moved to the new average, three re-entries left", [o["role"] for o in ps["orders"]] == ["target"] + ["re-entry"] * 3
      and abs(ps["orders"][0]["price"] / ps["entry"] - 1.006) < 1e-9, str(ps["orders"]))
bot, ex, feed, alerts, sig = make(votes=(0, 5))
step(bot, feed)
step(bot, feed)
step(bot, feed)
ps = bot.status["positions"][0]
check("short position: the target is a buy below the price, the re-entries are sells above", ps["side"] == "short" and ps["orders"][0]["role"] == "target" and ps["orders"][0]["side"] == "buy"
      and ps["orders"][0]["price"] < ps["entry"] and all(o["role"] == "re-entry" and o["side"] == "sell" and o["price"] > ps["entry"] for o in ps["orders"][1:]), str(ps["orders"]))
ex.s["positions"].clear()                                   # the position vanished while orders are still resting
feed.t += 20
bot._orders_refresh(ex.snapshot(), feed.now())
bot._publish(ex.snapshot(), feed.now())
check("orders resting on a market that has no position are listed apart, so a stray one is seen", len(bot.status["other_orders"]) == 4 and bot.status["other_orders"][0]["role"] == "open")
def boom(symbols):
    raise RuntimeError("exchange said no")
ex.open_orders = boom
feed.t += 20
bot._orders_refresh(ex.snapshot(), feed.now())
bot._publish(ex.snapshot(), feed.now())
check("a failed read keeps the last list and says so", len(bot.status["other_orders"]) == 4 and "exchange said no" in bot.status["orders_error"])

# ---- 18. leverage follows the coin's volatility
LV = core.Bot._sl_leverage
check("leverage: BTC-like spacing (0.87%) keeps the 10x that was set", LV(10, 0.0087, [1] * 5) == 10)
check("leverage: IDOL-like spacing (5.5%) comes down to 5x, BTW-like (6.5%) to 4x", (LV(10, 0.055, [1] * 5), LV(10, 0.0646, [1] * 5)) == (5, 4), str((LV(10, 0.055, [1] * 5), LV(10, 0.0646, [1] * 5))))
check("leverage: never above the setting, never below 1", LV(3, 0.055, [1] * 5) == 3 and LV(10, 0.30, [1] * 5) == 1 and LV(20, 0.002, [1] * 5) == 20)
def inside(L, stepf, w):
    """True if, at leverage L, every re-entry price is reached before the liquidation price of the entries filled so far."""
    spent = qty = 0.0
    for k in range(len(w)):
        price = 1 - k * stepf
        spent, qty = spent + w[k], qty + w[k] / price
        liq = spent / qty * (1 - 1 / L + core.MMR)
        if liq >= 1 - (k + 1) * stepf:
            return False
    return True
grid = [(st_, w) for st_ in (0.002, 0.0087, 0.02, 0.055, 0.0646, 0.1) for w in ([1] * 5, [1, 1.5, 2.25, 3.4, 5.1], [1] * 9, [1] * 3)]
check("leverage: at the leverage chosen, every re-entry fits before liquidation, with a step to spare after the last (24 spacing and size mixes)",
      all(inside(LV(20, st_, w), st_, w) for st_, w in grid), str([(st_, len(w), LV(20, st_, w)) for st_, w in grid if not inside(LV(20, st_, w), st_, w)]))
check("leverage: and it is not lower than it has to be: two steps more would no longer fit", all(LV(20, st_, w) == 20 or not inside(LV(20, st_, w) + 2, st_, w) for st_, w in grid))

bot, ex, feed, alerts, sig = make(unit=0.014, risk_pct=0.2)              # a coin that moves 1.4% per 15 minutes: spacing 5.6%
step(bot, feed, minutes=1)
lad, p = row(bot)["lad"], ex.snapshot().positions[0]
check("volatile coin: the ladder starts at 5x instead of the 10x set, and says why", lad["L"] == 5 and p.leverage == 5 and abs(lad["stepf"] - 0.056) < 1e-9
      and any("lowered from 10x" in m for k, m in alerts), str(lad["L"]))
check("volatile coin: the money set aside stays 20% of the account; entries are 5x of a fifth of it", abs(lad["budget"] - 200) < 1e-6 and abs(lad["sizes"][0] - 200) < 1e-6
      and abs(p.notional - 200) < 4, str(lad["sizes"]))
step(bot, feed)
filled = [1]
for k in range(4):
    lvl = row(bot)["lad"]["levels"][k]
    check(f"volatile coin: re-entry {k + 1} sits inside the liquidation price of the entries before it", row(bot)["lad"]["liq"] < lvl, f"{row(bot)['lad']['liq']} {lvl}")
    step(bot, feed, lvl * 0.9995)
    step(bot, feed, minutes=1)
    filled.append(row(bot)["lad"]["rungs"])
check("volatile coin: all four re-entries filled before liquidation (at 10x the last two could not)", filled == [1, 2, 3, 4, 5] and not ex.s["liquidations"], str(filled))
bot, ex, feed, alerts, sig = make(votes=(0, 0), unit=0.014)
step(bot, feed)
pl = row(bot)["plan"]
check("before any signal the card already knows the leverage it would use and the entry size", (pl["L"], pl["L_set"]) == (5, 10) and abs(pl["entry"] - 200) < 1e-6 and pl["why"] is None
      and row(bot)["block"] is None, str(pl))

# ---- 19. a coin whose smallest order is bigger than the entries
bot, ex, feed, alerts, sig = make(votes=(0, 0), risk_pct=0.05)
feed.min_usdt = lambda sym, price: 160.0 * price / 60000.0               # this market takes nothing under 160 USDT (at 60,000)
step(bot, feed)
r0 = row(bot)
check("too-small entries are flagged before any signal: the card says NOT TRADING and why", r0["block"] is not None and "is 164 USDT" in r0["block"]
      and "orders are 100 USDT" in r0["block"] and "needs a margin budget of 8.2% of equity per trade at 10x (now 5.0%)" in r0["block"], str(r0["block"]))
sig["votes"] = (5, 0)
step(bot, feed)
step(bot, feed)
check("when the signal comes no order is sent, no ladder is started on the books either, and one alert says NOT TRADING", ex.s["orders"] == 0 and not ex.snapshot().positions
      and row(bot)["lad"] is None and row(bot)["lstat"] is None and len([m for k, m in alerts if "NOT TRADING" in m]) == 1 and not [m for k, m in alerts if "Error" in m], str(alerts[-2:]))
try:
    ex.open_position(SYM, "long", 100.0)
    refused = False
except ValueError:
    refused = True
check("the practice account itself refuses an order under the market's minimum, like the exchange would", refused and ex.s["orders"] == 0)
bot, ex, feed, alerts, sig = make(risk_pct=0.085)
feed.min_usdt = lambda sym, price: 160.0 * price / 60000.0
step(bot, feed)
check("with enough money per ladder the same coin trades", row(bot)["block"] is None and row(bot)["lad"]["live"] is True and len(ex.snapshot().positions) == 1, str(row(bot)["block"]))

# ---- 20. a re-entry the exchange refuses is reported once, the rest still go out
bot, ex, feed, alerts, sig = make()
real_limit, calls = ex.place_limit, []
def picky(symbol, side, usdt, price):
    calls.append(price)
    if len(calls) % 4 == 2:                                  # the second re-entry of every round is refused
        raise ValueError(f"order too small for {symbol}: {usdt:.2f} USDT")
    return real_limit(symbol, side, usdt, price)
ex.place_limit = picky
step(bot, feed)
step(bot, feed)
n1 = len(calls)
for _ in range(5):
    step(bot, feed)
check("a refused re-entry: the other three rest on the exchange, the target is set, and the card says which one is missing", len(ex.s["limits"]) == 3
      and "tp" in ex.s["positions"][f"{SYM}|long"] and "Not every DCA order could be placed: DCA order 2" in (row(bot)["block"] or ""), str(row(bot)["block"]))
check("and it is not retried on every check, nor logged as an error", n1 == 4 and len(calls) == 4 and not [e for e in bot.st["events"] if e["kind"] == "error"], f"{n1} {len(calls)}")

# ---- 21. the scoreboard keeps ladders with orders apart from books-only ones
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
sig["votes"] = (0, 0)
step(bot, feed, row(bot)["lad"]["tp"] * 1.0005)
step(bot, feed, minutes=1)
bot.command("strategy_set", {"id": bot.S["strategies"][0]["id"], "fields": {"trade": False}})
sig["votes"] = (5, 0)
step(bot, feed, minutes=61)                                 # past the same-direction wait
sig["votes"] = (0, 0)
step(bot, feed, row(bot)["lad"]["tp"] * 1.0005)
ls = row(bot)["lstat"]
check("one ladder with orders and one watched: counted apart, in USDT", (ls["real"]["n"], ls["book"]["n"], ls["n"]) == (1, 1, 2) and ls["real"]["usdt"] > 0 and ls["book"]["usdt"] > 0
      and abs(ls["real"]["usdt"] + ls["book"]["usdt"] - sum(q["usdt"] for q in ls["recent"])) < 1e-9, str(ls))
old = bot.st["strat"][bot.S["strategies"][0]["id"]]["lstat"]
del old["real"], old["book"]                                # a scoreboard saved by v2.6 / v2.7
bot._publish(ex.snapshot(), feed.now())
ls = row(bot)["lstat"]
check("a scoreboard from an earlier version is split the same way from the ladders it still lists", (ls["real"]["n"], ls["book"]["n"]) == (1, 1) and ls["real"]["usdt"] > 0)

# ---- 22. paused: nothing starts, on the exchange or on the books
bot, ex, feed, alerts, sig = make()
bot.command("pause", {})
step(bot, feed)
step(bot, feed, minutes=5)
check("paused with the signals agreeing: no order, and no ladder on the books either", row(bot)["lad"] is None and ex.s["orders"] == 0 and row(bot)["lstat"] is None)
bot.command("resume", {})
step(bot, feed)
check("resumed: the next check starts a ladder with orders", row(bot)["lad"] is not None and row(bot)["lad"]["live"] is True and len(ex.snapshot().positions) == 1)
bot, ex, feed, alerts, sig = make(trade=False)
step(bot, feed)
ss = bot.st["strat"][bot.S["strategies"][0]["id"]]
bot.S["strategies"][0]["trade"] = True                       # what an earlier version could leave behind: a trading rule holding a books-only ladder
sig["votes"] = (0, 0)
step(bot, feed)
check("a trading rule holding a books-only ladder from an earlier version drops it", ss["lad"] is None and row(bot)["lad"] is None)
sig["votes"] = (5, 0)
step(bot, feed)
check("and trades at the next signal", row(bot)["lad"]["live"] is True and len(ex.snapshot().positions) == 1)

# ---- 23. the record of each finished trade, for the Log
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
entry = ex.snapshot().positions[0].entry
lvl = row(bot)["lad"]["levels"][0]
step(bot, feed, lvl * 0.9995)
step(bot, feed, minutes=1)
tp = row(bot)["lad"]["tp"]
sig["votes"] = (0, 0)
step(bot, feed, tp * 1.0005)
step(bot, feed, minutes=1)
tr = bot.status["trades"]
t = tr[-1] if tr else {}
check("a finished trade is filed once, with coin, side, result in USDT and number of entries", len(tr) == 1 and (t["symbol"], t["dir"], t["entries"], t["how"], t["live"]) == (SYM, 1, 2, "target", True)
      and t["usdt"] > 0 and abs(t["usdt"] - row(bot)["lstat"]["real"]["usdt"]) < 1e-9, str(t))
check("its details hold the exact prices: the entry as the exchange filled it, the re-entry at its order price, the exit at the target",
      len(t["fills"]) == 2 and abs(t["fills"][0]["price"] - entry) < 1e-9 and entry != 60000.0 and abs(t["fills"][1]["price"] - lvl) < 1e-9
      and abs(t["out"] - tp) < 1e-9 and t["fills"][0]["t"] < t["fills"][1]["t"] <= t["t1"] and abs(t["fills"][0]["usdt"] - 400) < 1e-6, str(t.get("fills")))
check("and the fees paid: taker on the entry, maker on the re-entry and on the exit", abs(t["fees"] - (400 * (bot.cost_side) + 400 * 0.00018 + 800 * (tp / t["avg"]) * 0.00018)) < 0.02 and t["fees"] > 0, str(t.get("fees")))
bot2, ex2, feed2, alerts2, sig2 = make(trade=False)
step(bot2, feed2)
sig2["votes"] = (0, 0)
step(bot2, feed2, row(bot2)["lad"]["tp"] * 1.001)
check("a watch-only ladder is not listed among the trades", bot2.status["trades"] == [] and len(bot2.st["trades"]) == 1 and bot2.st["trades"][0]["live"] is False)
old_state = json.loads(json.dumps(bot.st))
del old_state["trades"]
path2 = os.path.join(tempfile.mkdtemp(), "s.json")
json.dump(old_state, open(path2, "w"))
bot3 = core.Bot(bot.cfg, ex, path2, clock=feed.now)
t3 = bot3.st["trades"]
check("upgrading: ladders finished under an earlier version are carried into the list with what was stored for them", len(t3) == 1 and t3[0]["old"] is True and t3[0]["fills"] == []
      and abs(t3[0]["usdt"] - t["usdt"]) < 1e-9 and (t3[0]["entries"], t3[0]["dir"], t3[0]["live"]) == (2, 1, True) and abs(t3[0]["out"] - tp) < 1e-9, str(t3))

# ---- 24. a coin turned off keeps its position
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
bot.command("coin_rule", {"id": bot.S["strategies"][0]["id"]})
r = bot.command("coin_off", {"symbol": SYM})
step(bot, feed)
check("coin off with a ladder open: the position, its target and its four re-entries all stay", r["ok"] and "stays" in r["msg"] and len(ex.snapshot().positions) == 1
      and len(ex.s["limits"]) == 4 and "tp" in ex.s["positions"][f"{SYM}|long"] and bot.S["strategies"][0]["trade"] is False and row(bot)["lad"]["live"] is True, r["msg"])
step(bot, feed, row(bot)["lad"]["levels"][0] * 0.9995)
step(bot, feed, minutes=1)
check("the ladder keeps working while the coin is off: a re-entry fills and the target follows", row(bot)["lad"]["rungs"] == 2 and len(ex.s["limits"]) == 3)
step(bot, feed, row(bot)["lad"]["tp"] * 1.0005)
step(bot, feed, minutes=1)
step(bot, feed, minutes=120)
n_orders = ex.s["orders"]
step(bot, feed, minutes=5)
check("after it closes at its target no new order is sent for that coin (its rule only watches now)", not ex.snapshot().positions and ex.s["limits"] == []
      and ex.s["orders"] == n_orders and not (row(bot)["lad"] or {}).get("live") and row(bot)["lstat"]["real"]["n"] == 1, str(row(bot)["lad"]))
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
bot.command("coin_off", {"symbol": SYM})
r = bot.command("close", {"symbol": SYM, "side": "long"})
step(bot, feed, minutes=1)
check("a coin that is off can still be closed by hand from the Overview: position and orders gone", r["ok"] and not ex.snapshot().positions and ex.s["limits"] == [], r["msg"])

# ---- 25. commands from the app run at once
bot, ex, feed, alerts, sig = make(votes=(0, 0))
step(bot, feed)
for c in ("ETH", "SOL", "XRP"):
    bot.command("strategy_copy", {"id": bot.S["strategies"][0]["id"], "symbols": [f"{c}/USDT:USDT"]})
n_rules = len(bot.S["strategies"])
seen = []
real_fast = bot._fast
bot._fast = lambda sym, now: (seen.append(sym), real_fast(sym, now))[1]
import threading
box = {}
th = threading.Thread(target=lambda: box.update(r=bot.submit("pause", {}, wait=5)))
th.start()
while bot._q.empty():
    time.sleep(0.01)
feed.t += 60
bot.step()
check("a check that finds a command waiting stops before working through the rules", n_rules == 4 and bot.yielded is True and seen == [], f"{n_rules} {seen}")
bot.drain()
th.join()
check("the command runs right then and the app gets the real answer", box["r"]["ok"] and "paused" in box["r"]["msg"] and not box["r"].get("queued") and bot.S["paused"] is True, str(box))
feed.t += 1
bot.step()
check("the check that follows runs every rule", bot.yielded is False and len(seen) == 4, str(seen))
r = bot.submit("resume", {}, wait=0.05)                      # nobody runs the queue within the wait
check("a command that is still waiting is reported as queued, not as failed", r["ok"] and r.get("queued") and "will apply it" in r["msg"] and bot.S["paused"] is True, str(r))
bot.drain()
check("and it is applied as soon as the bot gets to it", bot.S["paused"] is False)
r = bot.submit("strategy_delete", {"id": "no-such-rule"}, wait=0.05)
bot.drain()
check("a queued command that then fails is written where it is seen, in red", any(e["kind"] == "error" and "could not be applied" in e["msg"] for e in bot.st["events"]))

# ---- 26. reset the practice balance, keep the rules
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
step(bot, feed, row(bot)["lad"]["levels"][0] * 0.9995)
step(bot, feed, minutes=1)
rules_before = json.dumps(bot.S["strategies"], sort_keys=True)
r = bot.command("paper_reset", {})
step(bot, feed, 60000.0)
snap = ex.snapshot()
check("practice reset: balance back to the base stake, no positions, no resting orders", r["ok"] and abs(ex.s["wallet"] - 1000.0) < 400 and ex.s["limits"] == []
      and bot.status["trades"] == [] and bot.st["hwm"] <= 1000.0 + 1e-6, f"{r} {ex.s['wallet']}")
check("practice reset: the rules and settings are exactly as they were", json.dumps(bot.S["strategies"], sort_keys=True) == rules_before)
check("practice reset: scoreboards start over and the bot trades on from the fresh balance", row(bot)["lstat"] is None and row(bot)["lad"] is not None
      and abs(row(bot)["lad"]["budget"] - 200) < 1e-6, str(row(bot)["lad"] and row(bot)["lad"]["budget"]))
class NoReset:
    NAME, CAN_BANK = "WEEX", False
bot.ex = NoReset()
bot.cfg = dict(bot.cfg, mode="live")
r = bot.command("paper_reset", {})
check("the reset is refused outside the practice account", r["ok"] is False and "only the demo account" in r["msg"], str(r))

# ---- 27. fewer requests per check
from tb.exchange import _Quotes
class X:
    def __init__(self):
        self.calls, self.now, self.tick_ok = [], 1_800_000_000_000, True
    def fetch_tickers(self, symbols=None, params=None):
        self.calls.append("tickers")
        if not self.tick_ok:
            raise RuntimeError("no tickers")
        return {"BTC/USDT:USDT": {"last": 60000.0}, "ETH/USDT:USDT": {"last": 1650.0}}
    def fetch_ohlcv(self, symbol, tf, since=None, limit=None):
        self.calls.append(f"candles {symbol.split('/')[0]} {tf}")
        dur = self.parse_timeframe(tf) * 1000
        last_open = self.now // dur * dur
        return [[last_open - k * dur, 1, 1, 1, 100.0 + k, 5] for k in range(limit)]
    def parse_timeframe(self, tf):
        return {"1m": 60, "5m": 300, "15m": 900}[tf]
    def milliseconds(self):
        return self.now
q, x = _Quotes(), X()
prices = [q.last(x, "BTC/USDT:USDT"), q.last(x, "ETH/USDT:USDT"), q.last(x, "BTC/USDT:USDT")]
check("last prices: one request serves every coin", prices == [60000.0, 1650.0, 60000.0] and x.calls == ["tickers"], str(x.calls))
check("a coin the list does not have falls back to its own request", q.last(x, "SOL/USDT:USDT") == 100.0 and x.calls[-1] == "candles SOL 1m")
x.calls.clear()
a1 = q.closed(x, "BTC/USDT:USDT", "5m", 50)
a2 = q.closed(x, "BTC/USDT:USDT", "5m", 50)
check("candles: the same closed candles are not fetched twice", a1 == a2 and len(a1) == 49 and x.calls == ["candles BTC 5m"], str(x.calls))
x.now += 5 * 60 * 1000 + 2000
a3 = q.closed(x, "BTC/USDT:USDT", "5m", 50)
check("candles: fetched again once a new candle can have closed", x.calls == ["candles BTC 5m"] * 2 and a3[-1][0] > a1[-1][0])
q2, x2 = _Quotes(), X()
x2.tick_ok = False
p1, p2 = q2.last(x2, "BTC/USDT:USDT"), q2.last(x2, "BTC/USDT:USDT")
check("if the one-request list fails, each price comes from its own request and the list is not retried every time", p1 == p2 == 100.0 and x2.calls.count("tickers") == 1, str(x2.calls))

# ---- 28. how a position closed is judged by where the price went, not by where it is when the bot looks
def gone(bot, ex, feed, px_now, rng):
    """The exchange closed the position some time ago; the bot looks now, with the price somewhere else."""
    ex.s["positions"].clear()
    ex.s["limits"] = []
    feed.price_range = lambda sym, since: rng
    sig["votes"] = (0, 0)
    step(bot, feed, px_now, minutes=1)
    return bot.st["trades"][-1]
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
tp = row(bot)["lad"]["tp"]
t = gone(bot, ex, feed, tp * 0.99, (tp * 0.985, tp * 1.001))
check("the target filled and the price then fell back 1%: still booked as a target, at the target price, with a gain", (t["how"], t["entries"]) == ("target", 1)
      and abs(t["out"] - tp) < 1e-9 and t["usdt"] > 0, str({k: t[k] for k in ("how", "out", "usdt")}))
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
liq, tp = row(bot)["lad"]["liq"], row(bot)["lad"]["tp"]
t = gone(bot, ex, feed, liq * 1.02, (liq * 0.999, tp * 0.99))
check("liquidated on a spike down that has since recovered: booked as a liquidation, entry margin lost", t["how"] == "liquidated" and abs(t["out"] - liq) < 1e-9
      and abs(t["usdt"] + 40) < 1.0, str({k: t[k] for k in ("how", "out", "usdt")}))
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
tp = row(bot)["lad"]["tp"]
t = gone(bot, ex, feed, tp * 0.995, (tp * 0.99, tp * 0.998))
check("gone with the price never at the target nor at the liquidation price: booked as closed outside the bot, at the price now", t["how"] == "closed outside the bot"
      and abs(t["out"] - tp * 0.995) < 1e-6, str({k: t[k] for k in ("how", "out", "usdt")}))
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
mark = ex.snapshot().positions[0].mark
r = bot.command("close", {"symbol": SYM, "side": "long"})
t = bot.st["trades"][-1] if bot.st["trades"] else {}
check("closed by hand from the Overview: filed at once as closed by hand, at the price it was closed at", r["ok"] and t.get("how") == "closed by hand" and abs(t["out"] - mark) < 1e-6
      and t["usdt"] < 0 and row(bot)["lad"] is None and not ex.snapshot().positions and ex.s["limits"] == [], str(t))
check("and the same-direction wait counts from that close", bot.st["strat"][bot.S["strategies"][0]["id"]]["last_exit"]["dir"] == 1)

# ---- 29. a ladder that was already open when v2.9 was installed
bot, ex, feed, alerts, sig = make()
step(bot, feed)
step(bot, feed)
lad = bot.st["strat"][bot.S["strategies"][0]["id"]]["lad"]
for k in ("fills", "seen"):
    lad.pop(k, None)                                        # what v2.8 left in the state file
step(bot, feed, lad["levels"][0] * 0.9995)
step(bot, feed, minutes=1)
tp = row(bot)["lad"]["tp"]
sig["votes"] = (0, 0)
step(bot, feed, tp * 1.0005)
step(bot, feed, minutes=1)
t = bot.st["trades"][-1]
check("it finishes normally and is filed with first price, average and exit, without pretending to know each fill", (t["how"], t["entries"], t["fills"]) == ("target", 2, [])
      and t["first"] == 60000.0 and abs(t["out"] - tp) < 1e-9 and t["usdt"] > 0, str(t))

sys.exit(0 if ok else 1)
