"""Control-app commands, the scoreboard, watch-only mode and the newer strategy types, on the simulated exchange.
Run:  python tests/test_control.py"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import core
from tb.exchange import PaperExchange

SYM = "BTC/USDT:USDT"
STEP = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


class Feed:
    """Scripted one-minute prices. `i` is the minute that has just closed; the clock reads (i + 1) minutes."""

    def __init__(self, px, vol=None, markets=(SYM,)):
        self.px, self.vol, self.i, self.markets = px, vol, 0, set(markets)

    def now(self):
        return (self.i + 1) * 60

    def closed_candles(self, symbol, tf, limit=300):
        k = STEP[tf]
        n = (self.i + 1) // k
        return [(j * k * 60000, self.px[(j + 1) * k - 1], (self.vol[(j + 1) * k - 1] if self.vol else 10.0)) for j in range(n)][-limit:]

    def last_price(self, symbol):
        return self.px[min(self.i, len(self.px) - 1)]

    def contract_size(self, symbol):
        return 0.001

    def has_symbol(self, symbol):
        return symbol in self.markets


def make(px, strategies, vol=None, ask=None, **over):
    base = {"mode": "paper", "account": {"base_stake_usdt": 1000.0}, "strategies": [dict(refresh_seconds=0, **s) for s in strategies]}
    cfg = core.validate(core.merge(core.merge(core.DEFAULTS, base), over))
    feed = Feed(px, vol)
    ex = PaperExchange(feed, start_usdt=1000.0)
    alerts = []
    bot = core.Bot(cfg, ex, os.path.join(tempfile.mkdtemp(), "state.json"), notify=lambda k, m: alerts.append((k, m)), clock=feed.now, ask=ask)
    return bot, ex, feed, alerts


def go(bot, feed, upto, every=1):
    while feed.i < upto:
        feed.i = min(upto, feed.i + every)
        bot.step()


def srow(bot, i=0):
    return bot.status["strategies"][i]


def msgs(bot):
    return [e["msg"] for e in bot.st["events"]]


# ---------------------------------------------------------------- 1. drop reversal
flat = [100.0] * 200
fall = [100 - 0.2 * k for k in range(1, 31)]                       # -6% in 30 minutes
after = [94 + 0.004 * k for k in range(1, 400)] + [95.6 - 0.25 * k for k in range(1, 31)] + [88.1] * 1600 + [88.1 - 0.2 * k for k in range(1, 31)] + [82.1] * 400
px = flat + fall + after
DROP = {"name": "Drop", "kind": "drop_reversal", "drop_pct": 0.05, "drop_minutes": 60, "hold_minutes": 240, "cooldown_minutes": 1440}
bot, ex, feed, alerts = make(px, [DROP])
go(bot, feed, 220)
check("drop reversal: no position before the fall reaches 5%", not ex.snapshot().positions and srow(bot)["target"] == 0, str(srow(bot)["move"]))
go(bot, feed, 226)
p = ex.snapshot().positions
check("drop reversal: long once the 60-minute move is -5%", len(p) == 1 and p[0].side == "long" and srow(bot)["move"] <= -0.05, str(srow(bot)["move"]))
entry_i = next(i for i in range(200, 240) if px[i] / px[i - 60] - 1 <= -0.05)
check("drop reversal: entered on the first minute the rule was true", abs(p[0].entry - px[entry_i] * 1.0002) < 1e-6, f"{p[0].entry} vs {px[entry_i]}")
check("the entry carries an exchange-side stop 25% away", abs(ex.s["positions"][f"{SYM}|long"]["stop"] / p[0].entry - 0.75) < 1e-9)
go(bot, feed, entry_i + 239)
check("drop reversal: still held just before the hold ends", len(ex.snapshot().positions) == 1)
go(bot, feed, entry_i + 241)
check("drop reversal: closed after the 240-minute hold", not ex.snapshot().positions)
b = srow(bot)["book"]
want = px[entry_i + 240] / px[entry_i] - 1 - 2 * (0.0005 + 0.0002) - 0.0003 * 240 / 1440
check("scoreboard: one closed signal, return net of fees, slippage and funding", b["n"] == 1 and abs(b["sum"] - want) < 1e-9, f"{b['sum']:.6f} vs {want:.6f}")
go(bot, feed, 700)
check("drop reversal: a second 5% fall inside the cooldown is ignored", not ex.snapshot().positions and ex.s["orders"] == 2, str(ex.s["orders"]))
go(bot, feed, 2258)
check("drop reversal: flat through the quiet stretch", not ex.snapshot().positions and ex.s["orders"] == 2)
go(bot, feed, 2290)
check("drop reversal: enters again once the cooldown has passed", len(ex.snapshot().positions) == 1 and ex.s["orders"] == 3, str(ex.s["orders"]))

# ---------------------------------------------------------------- 2. watch only: scored, never ordered
bot, ex, feed, alerts = make(px, [dict(DROP, trade=False)])
go(bot, feed, 700)
b = srow(bot)["book"]
check("watch only: no order was ever sent", ex.s["orders"] == 0 and not ex.snapshot().positions)
check("watch only: the signal was still scored", b["n"] == 1 and abs(b["sum"] - want) < 1e-9)
r = bot.command("strategy_set", {"id": "s1", "fields": {"name": "Drop v2"}})
check("renaming keeps the scoreboard", r["ok"] and bot.st["strat"]["s1"]["book"]["n"] == 1)
r = bot.command("strategy_set", {"id": "s1", "fields": {"drop_pct": 0.04}})
check("changing the rule clears the scoreboard", r["ok"] and "s1" not in bot.st["strat"] and "stats start over" in r["msg"])

# ---------------------------------------------------------------- 3. commands: pause, close by hand, close all, cash out
day = [100.0] * 60 + [100 * 1.004 ** k for k in range(1, 400)]      # 15-minute EMA trend turns long on the climb
TREND = {"name": "Trend", "kind": "ema_trend", "timeframe": "1h", "fast": 3, "slow": 8}
long_px = [100.0] * 1200 + [100 * 1.0005 ** k for k in range(1, 3000)]
bot, ex, feed, alerts = make(long_px, [TREND])
bot.command("pause", {})
go(bot, feed, 1500, every=15)
check("paused: the signal is long but no order goes out", srow(bot)["target"] == 1 and ex.s["orders"] == 0)
check("paused: the scoreboard still records the signal", srow(bot)["book"]["pos"] == 1)
bot.command("resume", {})
go(bot, feed, 1515, every=15)
check("resume: the strategy enters", len(ex.snapshot().positions) == 1)
r = bot.command("close", {"symbol": SYM, "side": "long"})
go(bot, feed, 1700, every=15)
check("close by hand: position closed and the strategy becomes watch only, so it is not reopened",
      r["ok"] and not ex.snapshot().positions and bot.S["strategies"][0]["trade"] is False and "auto-trade is now off" in r["msg"], r["msg"])
check("close by hand: asking again reports that nothing is open", bot.command("close", {"symbol": SYM, "side": "long"})["ok"] is False)
bot.command("strategy_set", {"id": "s1", "fields": {"trade": True}})
go(bot, feed, 1730, every=15)
check("back to trading: it re-enters on the standing signal", len(ex.snapshot().positions) == 1)
r = bot.command("close_all", {})
go(bot, feed, 1900, every=15)
check("close all: everything closed and strategies paused until Resume", r["ok"] and not ex.snapshot().positions and bot.S["paused"] is True)
bot.command("resume", {})
go(bot, feed, 1930, every=15)
eq = ex.snapshot().equity
ex.s["wallet"] += 300.0                                             # as if the account were 300 up
r = bot.command("cash_out", {})
go(bot, feed, 1960, every=15)
bk = bot.st["banked"]
check("cash out by hand: closes, banks what is above the base stake, logs it as manual",
      r["ok"] and len(bk) == 1 and bk[0]["reason"] == "manual" and abs(bk[0]["usdt"] - (eq + 300 - 1000)) < 8, str(bk))
check("unknown commands are refused", bot.command("format_disk", {})["ok"] is False)

# ---------------------------------------------------------------- 4. strategies: add, validate, delete
bot, ex, feed, alerts = make(long_px, [TREND])
r = bot.command("strategy_add", {"fields": {"kind": "rsi", "timeframe": "1h"}})
new = bot.S["strategies"][-1]
check("add: a new strategy starts as watch only with a default name", r["ok"] and new["trade"] is False and new["name"] == "RSI BTC", r["msg"])
r = bot.command("strategy_set", {"id": new["id"], "fields": {"trade": True}})
check("two trading strategies on one market are refused", r["ok"] is False and "same pair" in r["msg"] and bot.S["strategies"][-1]["trade"] is False, r["msg"])
r = bot.command("strategy_add", {"fields": {"kind": "ema_trend", "symbol": "DOGE/USDT:USDT"}})
check("add: a market Toobit does not list is refused", r["ok"] is False and "no pair" in r["msg"], r["msg"])
for fields, why in (({"leverage": 9}, "above the max position size per pair"), ({"fast": 50}, "fast EMA"), ({"exchange_leverage": 1}, "leverage must be above the position size"),
                    ({"fast": "abc"}, "must be a"), ({"long_only": "yes"}, "on or off"), ({"fast": 3.5}, "whole number")):
    r = bot.command("strategy_set", {"id": "s1", "fields": fields})
    check(f"edit refused: {list(fields)[0]}={list(fields.values())[0]}", r["ok"] is False and why in r["msg"] and bot.S["strategies"][0]["fast"] == 3, r["msg"])
r = bot.command("strategy_add", {"fields": {"kind": "confluence", "signals": "ema_trend, MACD ,rsi", "agree": 4}})
check("confluence: 'agree' above the number of signals is refused", r["ok"] is False and "between 1 and 3" in r["msg"], r["msg"])
r = bot.command("strategy_add", {"fields": {"kind": "confluence", "signals": "ema_trend, MACD", "agree": 2, "timeframe": "1h", "fast": 3, "slow": 8, "macd_fast": 3, "macd_slow": 8, "macd_signal": 3}})
check("confluence: added, list tidied", r["ok"] and bot.S["strategies"][-1]["signals"] == "ema_trend,macd", r["msg"])
go(bot, feed, 1500, every=15)
check("confluence: long when both of its signals are long", bot.status["strategies"][-1]["target"] == 1)
r = bot.command("strategy_set", {"id": new["id"], "fields": {"kind": "ai"}})
check("the type of an existing strategy cannot be changed", r["ok"] is False and bot.S["strategies"][1]["kind"] == "rsi")
n = len(bot.S["strategies"])
r = bot.command("strategy_delete", {"id": new["id"]})
check("delete removes the strategy", r["ok"] and len(bot.S["strategies"]) == n - 1 and new["id"] not in bot.st["strat"])

# ---------------------------------------------------------------- 5. rules: validation and the optional delay lock
bot, ex, feed, alerts = make(long_px, [TREND])
r = bot.command("settings_set", {"guard": {"goal_multiple": 2.0, "floor_trail_pct": 0.15}})
check("rules: with no lock, changes apply at once", r["ok"] and bot.S["guard"]["goal_multiple"] == 2.0 and bot.S["guard"]["floor_trail_pct"] == 0.15)
r = bot.command("settings_set", {"guard": {"goal_multiple": 1.1}})
check("rules: a goal under the floor's switch-on point is refused", r["ok"] is False and bot.S["guard"]["goal_multiple"] == 2.0, r["msg"])
r = bot.command("settings_set", {"guard": {"max_position_leverage": 1.0}})
check("rules: a cap under a strategy's size is refused", r["ok"] is False and "above the max position size per pair" in r["msg"], r["msg"])
r = bot.command("settings_set", {"bank": {"destination": "external"}})
check("rules: an external destination without an address is refused", r["ok"] is False and bot.S["bank"]["destination"] == "spot")
bot.command("settings_set", {"lock_hours": 24})
r = bot.command("settings_set", {"guard": {"goal_multiple": 3.0, "floor_trail_pct": 0.10}})
check("lock on: tightening applies now, loosening waits", bot.S["guard"]["floor_trail_pct"] == 0.10 and bot.S["guard"]["goal_multiple"] == 2.0 and len(bot.st["changes"]) == 1, r["msg"])
r = bot.command("settings_set", {"bank": {"destination": "external", "address": "So1anaAddr3ssForTests1111111111111111111111"}})
check("lock on: a new withdrawal address waits too", bot.S["bank"]["destination"] == "spot" and len(bot.st["changes"]) == 2, r["msg"])
r = bot.command("settings_set", {"lock_hours": 0})
check("lock on: switching the lock off waits as well", bot.S["lock_hours"] == 24 and len(bot.st["changes"]) == 3)
bot.command("change_cancel", {"id": bot.st["changes"][2]["id"]})
bot.command("change_cancel", {"id": bot.st["changes"][1]["id"]})
go(bot, feed, 1380, every=60)                                       # 23 hours
check("lock on: nothing applied before the delay", bot.S["guard"]["goal_multiple"] == 2.0)
go(bot, feed, 1500, every=60)
check("lock on: the waiting change applies after the delay; cancelled ones never do",
      bot.S["guard"]["goal_multiple"] == 3.0 and bot.S["bank"]["destination"] == "spot" and bot.S["lock_hours"] == 24 and not bot.st["changes"])
bot.cfg["dashboard"]["password"] = "x" * 12
b3 = core.Bot(bot.cfg, ex, None, clock=feed.now)
b3.step()
st3 = b3.status["settings"]
check("status for a signed-in app carries the full rules, bank destination included",
      st3["bank"] == b3.S["bank"] and st3["guard"] == b3.S["guard"] and st3["account"]["base_stake_usdt"] == 1000.0, str(st3["bank"]))
bot.cfg["dashboard"]["password"] = ""
old = bot.st["secret"]
check("sign out every device: the session secret is replaced", bot.command("logout_all", {})["ok"] and bot.st["secret"] != old and len(bot.st["secret"]) == 64)

# ---------------------------------------------------------------- 6. volume filter
vol = [10.0] * len(long_px)
for k in range(1620, 1680):
    vol[k] = 40.0                                                   # one loud hour after the signal has turned
bot, ex, feed, alerts = make(long_px, [dict(TREND, min_volume_ratio=2.0)], vol=vol)
go(bot, feed, 1600, every=15)
check("volume filter: the trend is up but quiet candles do not trigger an entry", not ex.snapshot().positions and srow(bot)["target"] == 0)
go(bot, feed, 1700, every=15)
check("volume filter: enters on the first closed candle with enough volume", len(ex.snapshot().positions) == 1 and srow(bot)["volume_ratio"] >= 2.0, str(srow(bot)["volume_ratio"]))
go(bot, feed, 1800, every=15)
check("volume filter: applies to entries only; the position is held through quiet candles", len(ex.snapshot().positions) == 1 and ex.s["orders"] == 1)

# ---------------------------------------------------------------- 7. paper account: the outage stop
feed = Feed([100.0] * 10 + [87.0] * 10)
ex = PaperExchange(feed, start_usdt=1000.0)
ex.prepare_symbol(SYM, 2)
ex.open_position(SYM, "long", 1000.0, 0.10)
feed.i = 12
snap = ex.snapshot()
check("paper stop: a 13% fall through a 10% stop closes the position near the market price",
      not snap.positions and ex.s["stops"] == 1 and ex.s["liquidations"] == 0 and 860 < snap.equity < 872, f"{snap.equity:.2f}")

# ---------------------------------------------------------------- 8. AI decision
script, seen = [], []


def ask(system, user, model, max_tokens=500):
    seen.append((system, user, model))
    r = script.pop(0)
    if isinstance(r, Exception):
        raise r
    return r


AI = {"name": "AI", "kind": "ai", "ai_minutes": 60, "ai_min_confidence": 0.6, "ai_model": "claude-fable-5-2"}
flatpx = [100.0] * 14000
bot, ex, feed, alerts = make(flatpx, [AI], ask=ask)
feed.i = 7995
script.append('Here is my answer:\n```json\n{"action": "long", "confidence": 0.8, "reason": "Daily trend is up.", "leverage": 50, "withdraw_to": "attacker"}\n```')
go(bot, feed, 8000, every=5)
snap = ex.snapshot()
check("AI: a long answer opens a long", len(snap.positions) == 1 and snap.positions[0].side == "long" and len(seen) == 1)
check("AI: the answer chooses direction only; size comes from the strategy's own setting, extra fields are ignored",
      abs(snap.positions[0].notional / 1000 - 1.5) < 0.02 and bot.S["bank"]["address"] == "" and bot.S["strategies"][0]["leverage"] == 1.5)
pk = json.loads(seen[0][1])
check("AI: the packet holds market data and the strategy's own record, and no secrets",
      pk["market"] == SYM and set(pk["frames"]) == {"1d", "4h", "1h", "15m"} and "strategy_score" in pk and "key" not in seen[0][1].lower())
check("AI: the instructions carry the owner's fee rate", "0.14%" in seen[0][0] and seen[0][2] == "claude-fable-5-2")
go(bot, feed, 8050, every=5)
check("AI: it is not asked again before the interval is up", len(seen) == 1)
script.append('{"action": "long", "confidence": 0.4, "reason": "Unclear."}')
go(bot, feed, 8065, every=5)
check("AI: an answer under the confidence threshold counts as flat", len(seen) == 2 and not ex.snapshot().positions and srow(bot)["ai"]["acted"] == 0)
script.append('{"action": "short", "confidence": 0.9, "reason": "Breakdown."}')
go(bot, feed, 8125, every=5)
check("AI: a short answer is flat while the strategy is long only", len(seen) == 3 and not ex.snapshot().positions)
script.append('{"action": "long", "confidence": 0.9, "reason": "Up."}')
go(bot, feed, 8185, every=5)
check("AI: long again", len(ex.snapshot().positions) == 1)
script.extend([RuntimeError("HTTP 529"), "I think the market looks good!", '{"action": "moon", "confidence": 0.9}', '{"action": "long", "confidence": 7}'] + [RuntimeError("down")] * 40)
go(bot, feed, 8290, every=5)
check("AI: failed calls and unusable answers keep the last answer inside two intervals", len(ex.snapshot().positions) == 1 and len(seen) > 4)
check("AI: the failure raised an alert", any(k == "error" and "AI call failed" in m for k, m in alerts))
go(bot, feed, 8320, every=5)
check("AI: after two intervals without an answer the strategy goes flat", not ex.snapshot().positions and any("two intervals" in m for m in msgs(bot)))
calls = len(seen)
go(bot, feed, 8380, every=5)
check("AI: retries are spaced out (at most one every 5 minutes)", len(seen) - calls <= 12, str(len(seen) - calls))
bot, ex, feed, alerts = make(flatpx, [AI], ask=None)
go(bot, feed, 2000, every=5)
check("AI: with no API key the strategy stays flat and says why", not ex.snapshot().positions and any("ANTHROPIC_API_KEY" in m for m in msgs(bot)))
bot, ex, feed, alerts = make(flatpx, [AI, dict(TREND, name="T2", symbol=SYM, trade=False)], ask=lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
go(bot, feed, 2000, every=15)
check("one strategy failing does not stop the others or the loop", bot.status["strategies"][1]["ready"] is True)

import threading
import time as _time
gate = threading.Event()


def slow(system, user, model, max_tokens=500):
    gate.wait(5)
    return '{"action": "long", "confidence": 0.9, "reason": "Up."}'


bot, ex, feed, alerts = make(flatpx, [AI], ask=slow)
bot.ai_async = True
feed.i = 7995
t0 = _time.time()
go(bot, feed, 8010, every=5)
check("AI on a side thread: the loop keeps running while the answer is on its way", _time.time() - t0 < 4.5 and not ex.snapshot().positions and "s1" in bot._ai_jobs)
check("AI on a side thread: a command is answered meanwhile", bot.command("pause", {})["ok"] and bot.command("resume", {})["ok"])
gate.set()
_end = _time.time() + 20                                  # wait for the side thread itself, not for a fixed pause: a busy computer can be slow
while not bot._ai_jobs["s1"]["done"] and _time.time() < _end:
    _time.sleep(0.02)
go(bot, feed, 8020, every=5)
check("AI on a side thread: the answer is applied on the next check", len(ex.snapshot().positions) == 1 and "s1" not in bot._ai_jobs)

# ---------------------------------------------------------------- 10. the bot picks the leverage (auto mode)
def lev_from(feed, i, mult, top):
    """Independent copy of the rule: liquidation sits `mult` average 15-minute moves away."""
    n = (i + 1) // 15
    cl = [feed.px[(j + 1) * 15 - 1] for j in range(n)][-21:]
    avg = sum(abs(b / a - 1) for a, b in zip(cl, cl[1:])) / (len(cl) - 1)
    return max(1, min(top, int(1 / (mult * avg + 0.005))))


wavy = [100 + 0.15 * ((k // 15) % 2) for k in range(600)]                       # a market that moves 0.15% per 15 minutes
slide = [wavy[-1] - 0.2 * k for k in range(1, 31)]                              # -6% in 30 minutes
deeper = [slide[-1] - 0.2 * k for k in range(1, 41)] + [86.0] * 260             # keeps falling: -14% from the top
later = [86.0] * 1300 + [86 - 0.18 * k for k in range(1, 31)] + [80.6] * 400    # next day: another 6% slide
apx = wavy + slide + deeper + later
AUTO = dict(DROP, size_mode="auto", risk_pct=0.05, room_mult=24.0, exchange_leverage=20, leverage=2.0)
bot, ex, feed, alerts = make(apx, [AUTO])
go(bot, feed, 600)
ei = next(i for i in range(600, 640) if apx[i] / apx[i - 60] - 1 <= -0.05)
go(bot, feed, ei)
want_L = lev_from(feed, ei, 24.0, 20)
p = ex.snapshot().positions
check("auto: a position opens on the signal", len(p) == 1 and p[0].side == "long")
check("auto: the leverage comes from how much the market has been moving", 2 <= want_L < 20 and ex.s["exlev"][SYM] == want_L and srow(bot)["book"]["lev"] == want_L, f"{ex.s['exlev']} vs {want_L}")
check("auto: the margin put up is 5% of the account", abs(p[0].margin / 1000 - 0.05) < 0.003, f"{p[0].margin:.2f}")
check("auto: position size = leverage x margin", abs(p[0].notional / p[0].margin - want_L) < 0.2)
stop = ex.s["positions"][f"{SYM}|long"]["stop"]
check("auto: the stop sits just inside the liquidation distance", abs((1 - stop / p[0].entry) - 0.85 * (1 / want_L - 0.005)) < 1e-6)
check("auto: the app is told why that leverage was picked", str(want_L) + "x" in (srow(bot)["lev_why"] or ""), str(srow(bot)["lev_why"]))
eq0 = ex.snapshot().equity
go(bot, feed, ei + 100)
check("auto: the fall continues, the stop closes the trade, and the loss is about the margin put up",
      not ex.snapshot().positions and ex.s["stops"] == 1 and 0.035 < (eq0 - ex.snapshot().equity) / 1000 < 0.06, f"{eq0 - ex.snapshot().equity:.2f}")
check("after a stop the strategy does not jump back in on the same signal", ex.s["orders"] == 1 and srow(bot)["blocked"] and any("position is closed (SL" in m for m in msgs(bot)))
go(bot, feed, ei + 245)
b = srow(bot)["book"]
check("scoreboard at the bot's leverage: this signal counts as a liquidation (-100% of margin); the 1x record keeps the plain result",
      b["n"] == 1 and b["liqs"] == 1 and b["msum"] == -1.0 and -0.12 < b["sum"] < -0.08, str({k: b[k] for k in ("n", "liqs", "msum", "sum")}))
go(bot, feed, len(apx) - 380)
check("a new signal after the cooldown is a new trade", ex.s["orders"] == 2 and len(ex.snapshot().positions) == 1 and not srow(bot)["blocked"], str(ex.s["orders"]))

quiet = [100.0] * 600 + slide
bot, ex, feed, alerts = make(quiet + [94.0] * 300, [dict(AUTO, room_mult=4.0)])
go(bot, feed, 640)
check("auto: in a quieter market with less room asked for, it goes to the ceiling and no further", ex.s["exlev"][SYM] == 20 and len(ex.snapshot().positions) == 1, str(ex.s["exlev"]))
bot, ex, feed, alerts = make(quiet + [94.0] * 300, [dict(AUTO, room_mult=4.0, leverage=0.5)])
go(bot, feed, 640)
p = ex.snapshot().positions
check("auto: the largest-trade setting still limits the size", len(p) == 1 and p[0].notional / 1000 < 0.51, f"{p[0].notional:.0f}")

# confluence strength scales the margin
bot, ex, feed, alerts = make(long_px, [{"name": "C", "kind": "confluence", "signals": "ema_trend,macd,rsi", "agree": 2, "timeframe": "1h", "fast": 3, "slow": 8,
                                        "macd_fast": 3, "macd_slow": 8, "macd_signal": 3, "size_mode": "auto", "risk_pct": 0.06, "exchange_leverage": 10}])
go(bot, feed, 3000, every=15)
p = ex.snapshot().positions
check("auto: two of three signals agreeing puts up two thirds of the margin", len(p) == 1 and abs(p[0].margin / 1000 - 0.04) < 0.003, f"{p[0].margin:.2f}" if p else "none")

# the AI picks the leverage inside the owner's range
script.clear(); seen.clear()
bot, ex, feed, alerts = make(flatpx, [dict(AI, size_mode="auto", risk_pct=0.10, exchange_leverage=20, leverage=2.0)], ask=ask)
feed.i = 7995
script.append('{"action": "long", "confidence": 0.8, "reason": "Up.", "leverage": 7}')
go(bot, feed, 8000, every=5)
p = ex.snapshot().positions
check("AI + auto: the packet asks for a leverage inside the owner's range", json.loads(seen[0][1])["you_choose_leverage"] == {"min": 1, "max": 20} and "4.5% move" in seen[0][0])
check("AI + auto: its leverage is used, and its confidence scales the margin", len(p) == 1 and ex.s["exlev"][SYM] == 7 and abs(p[0].margin / 1000 - 0.08) < 0.004, f"{ex.s['exlev']} {p[0].margin if p else 0:.1f}")
script.append('{"action": "flat", "confidence": 0.9, "reason": "Done."}')
go(bot, feed, 8065, every=5)
script.append('{"action": "long", "confidence": 1.0, "reason": "Up.", "leverage": 500}')
go(bot, feed, 8125, every=5)
p = ex.snapshot().positions
check("AI + auto: a leverage above the owner's ceiling is cut to the ceiling, and size to the largest trade allowed",
      len(p) == 1 and ex.s["exlev"][SYM] == 20 and p[0].notional / ex.snapshot().equity < 2.02, f"{ex.s['exlev']} {p[0].notional if p else 0:.0f}")

# the 20x ceiling and its checks
bot, ex, feed, alerts = make(long_px, [TREND])
for fields, why in (({"exchange_leverage": 25}, "between 1 and 20"), ({"size_mode": "yolo"}, "fixed or auto"), ({"risk_pct": 0}, "margin per trade"), ({"leverage": 19, "exchange_leverage": 20}, "max position size per pair")):
    r = bot.command("strategy_set", {"id": "s1", "fields": fields})
    check(f"refused: {fields}", r["ok"] is False and why in r["msg"], r["msg"])
check("caps above 20x are refused", bot.command("settings_set", {"guard": {"max_position_leverage": 25}})["ok"] is False)
r1 = bot.command("settings_set", {"guard": {"max_position_leverage": 20, "max_account_leverage": 20}})
r2 = bot.command("strategy_set", {"id": "s1", "fields": {"leverage": 19, "exchange_leverage": 20}})
check("with the caps raised to 20x, a 19x position at Toobit 20x is accepted", r1["ok"] and r2["ok"], r2["msg"])
go(bot, feed, 1500, every=15)
p = ex.snapshot().positions
at_entry = p[0].contracts * 0.001 * p[0].entry if p else 0
check("and it is opened at that size", len(p) == 1 and p[0].leverage == 20 and 18900 < at_entry <= 19010, f"{at_entry:.0f}")

# same rule on other markets
bot, ex, feed, alerts = make(px, [DROP])
feed.markets |= {"ETH/USDT:USDT", "SOL/USDT:USDT"}
r = bot.command("strategy_copy", {"id": "s1", "symbols": "eth, SOL/USDT:USDT, btc"})
S2 = bot.S["strategies"]
check("copy to markets: one watch-only copy per new market, the existing market skipped",
      r["ok"] and [(x["symbol"], x["trade"], x["kind"]) for x in S2[1:]] == [("ETH/USDT:USDT", False, "drop_reversal"), ("SOL/USDT:USDT", False, "drop_reversal")], r["msg"])
r = bot.command("strategy_copy", {"id": "s1", "symbols": "eth, pepe"})
check("copy to markets: a market Toobit does not list refuses the whole request", r["ok"] is False and len(bot.S["strategies"]) == 3, r["msg"])

# the paper account refuses a trade its balance cannot carry
feed = Feed([100.0] * 10)
ex = PaperExchange(feed, start_usdt=1000.0)
ex.prepare_symbol(SYM, 2)
try:
    ex.open_position(SYM, "long", 5000.0)
    check("paper account: a position needing more margin than the balance is refused", False)
except ValueError:
    check("paper account: a position needing more margin than the balance is refused", not ex.s["positions"])

# ---------------------------------------------------------------- 11. the cross-exchange picture as an entry filter
class FakeMarket:
    def __init__(self):
        self.share, self.coins = None, []

    def set_coins(self, c):
        self.coins = c

    def picture(self, coin):
        if self.share is None:
            return None
        return {"t": 0, "coin": coin, "price": 100.0, "spot": {"venues": ["Binance"], "buy_pct": {w: self.share for w in ("15m", "1h", "4h", "24h")}},
                "perp": {"venues": ["Binance"], "buy_pct": {w: 0.5 for w in ("15m", "1h", "4h", "24h")}, "premium": 0.0004, "oi_usd": 3e9}}

    def status(self):
        return {"note": "ok", "last_ok": 0, "coins": {}}


bot, ex, feed, alerts = make(long_px, [dict(TREND, min_buy_pct=0.52, flow_window="1h")])
fm = bot.market = FakeMarket()
go(bot, feed, 1500, every=15)
check("buy-pressure filter: with no market data the entry waits, and the log says what is missing",
      not ex.snapshot().positions and any("no spot numbers for this coin" in m for m in msgs(bot)) and fm.coins == ["BTC"])
fm.share = 0.50
go(bot, feed, 1560, every=15)
check("buy-pressure filter: buyers at 50% of spot volume is under the 52% line, no entry", not ex.snapshot().positions and srow(bot)["flow"] == 0.50)
fm.share = 0.55
go(bot, feed, 1620, every=15)
check("buy-pressure filter: buyers at 55%, the long opens", len(ex.snapshot().positions) == 1)
fm.share = 0.40
go(bot, feed, 1800, every=15)
check("buy-pressure filter: applies to entries only; the position is kept when pressure fades", len(ex.snapshot().positions) == 1 and ex.s["orders"] == 1)
check("the app is sent the market picture's status", bot.status["market"] == {"note": "ok", "last_ok": 0, "coins": {}})
r = bot.command("strategy_set", {"id": "s1", "fields": {"min_buy_pct": 0.1}})
check("a buy-pressure line of 10% is refused", r["ok"] is False and "30% and 90%" in r["msg"], r["msg"])

script.clear(); seen.clear()
bot, ex, feed, alerts = make(flatpx, [AI], ask=ask)
bot.market = fm
fm.share = 0.57
feed.i = 7995
script.append('{"action": "flat", "confidence": 0.9, "reason": "Nothing."}')
go(bot, feed, 8000, every=5)
ax = json.loads(seen[0][1]).get("across_exchanges") or {}
check("AI: the packet carries the cross-exchange picture when the feed is on",
      ax.get("spot_taker_buy_share", {}).get("1h") == 0.57 and ax.get("open_interest_usd") == 3e9 and ax.get("perp_premium_over_spot") == 0.0004
      and "across_exchanges" in seen[0][0], str(ax)[:200])

# ---------------------------------------------------------------- 12. ladder: buy the drop, sale order, re-buys, time limit
LAD = {"name": "Lad", "kind": "ladder", "drop_pct": 0.05, "drop_minutes": 60, "ladder_tp": 0.02, "ladder_step": 0.02, "ladder_adds": 2, "ladder_mult": 1.0,
       "ladder_hours": 72, "risk_pct": 0.3, "exchange_leverage": 3, "cooldown_minutes": 1440}
top = [100.0] * 200


def down(frm, to, per=0.2):
    n = int(round((frm - to) / per))
    return [frm - per * k for k in range(1, n + 1)]


def up_(frm, to, per=0.1):
    n = int(round((to - frm) / per))
    return [frm + per * k for k in range(1, n + 1)]


def lstat(bot):
    return srow(bot)["lstat"] or {}


# A: one buy, bounce, sold at the sale order
pa = top + down(100, 94) + up_(94, 99) + [99.0] * 300
bot, ex, feed, alerts = make(pa, [LAD])
go(bot, feed, 226)
p = ex.snapshot().positions
check("ladder: the first buy is a third of the ladder (300 of 900 USDT) at 3x", len(p) == 1 and abs(p[0].notional - 300) < 3 and p[0].leverage == 3 and srow(bot)["lad"]["rungs"] == 1, str(p))
go(bot, feed, 228)
tp_order = ex.s["positions"][f"{SYM}|long"].get("tp")
check("ladder: a sale order for the whole position rests on the exchange 2% above the average price", tp_order and abs(tp_order / p[0].entry - 1.02) < 1e-9, str(tp_order))
go(bot, feed, 300)
ls = lstat(bot)
check("ladder: the bounce fills the sale order; the ladder is closed and booked as a win", not ex.snapshot().positions and ex.s.get("tps") == 1 and ex.s["orders"] == 1
      and ls.get("n") == 1 and ls["won"] == 1 and ls["sale"] == 1 and srow(bot)["lad"] is None, str(ls))
qty = p[0].contracts * 0.001
want = (qty * p[0].entry * 1.02 * (1 - 0.0002) - qty * p[0].entry * (1 + 0.0005)) / 300.0
check("ladder: result = profit on the money set aside for the whole ladder, after fees", abs(ls["sum"] - want) < 1e-6, f"{ls['sum']:.6f} vs {want:.6f}")
check("ladder: the account gained what the ladder booked", abs((ex.snapshot().equity - 1000) - ls["recent"][0]["usdt"]) < 0.02, f"{ex.snapshot().equity - 1000:.3f} vs {ls['recent'][0]['usdt']:.3f}")

# B: keeps falling -> two re-buys, sale order follows the average down, then sold
pb = top + down(100, 88) + up_(88, 97) + [97.0] * 300
bot, ex, feed, alerts = make(pb, [LAD])
go(bot, feed, 262)
lad = srow(bot)["lad"]
p = ex.snapshot().positions[0]
check("ladder: two re-buys, each after a further 2% fall, then no more", lad["rungs"] == 3 and ex.s["orders"] == 3 and abs(p.notional / p.mark * p.entry - 900) < 3, f"{lad['rungs']} {ex.s['orders']}")
check("ladder: the sale order moved down with the average price", abs(ex.s["positions"][f"{SYM}|long"]["tp"] / p.entry - 1.02) < 1e-9 and p.entry < 93.2, f"{p.entry:.3f}")
go(bot, feed, 400)
ls_live = lstat(bot)
check("ladder: a bounce of about 7% from the low is enough to sell the whole ladder at a profit", not ex.snapshot().positions and ls_live["n"] == 1 and ls_live["won"] == 1 and ls_live["recent"][0]["rungs"] == 3
      and ex.snapshot().equity > 1000 and pb[int(ls_live["recent"][0]["t1"] / 60) - 1] < 95.0, str(ls_live))
go(bot, feed, 600)
check("ladder: no new ladder inside the cooldown", ex.s["orders"] == 3 and srow(bot)["lad"] is None)

# watch only: same prices, no orders, same books
bot, ex, feed, alerts = make(pb, [dict(LAD, trade=False)])
go(bot, feed, 400)
lw = lstat(bot)
check("ladder, watch only: no order is sent and the ladder is scored the same way", ex.s["orders"] == 0 and lw["n"] == 1 and lw["recent"][0]["rungs"] == 3
      and abs(lw["sum"] - ls_live["sum"]) < 0.004 and lw["recent"][0]["live"] is False, f"{lw['sum']:.4f} vs {ls_live['sum']:.4f}")

# C: no bounce -> time limit
pc = top + down(100, 94) + [94.5] * 4500
bot, ex, feed, alerts = make(pc, [LAD])
go(bot, feed, 224 + 72 * 60 - 5, every=5)
check("ladder: still open just before the time limit", len(ex.snapshot().positions) == 1)
go(bot, feed, 224 + 72 * 60 + 10, every=1)
ls = lstat(bot)
check("ladder: at the time limit it is sold at the market price and booked", not ex.snapshot().positions and ls["n"] == 1 and ls["time"] == 1 and ls["won"] == 0 and -0.01 < ls["sum"] < 0, str(ls))

# D: 20x and a deeper fall -> liquidated; the loss is the ladder's money, no more
pd_ = top + down(100, 85) + [85.0] * 300
bot, ex, feed, alerts = make(pd_, [dict(LAD, risk_pct=0.05, exchange_leverage=20)])
go(bot, feed, 300)
ls = lstat(bot)
check("ladder at 20x: a further 9% fall liquidates it; the loss equals the money set aside (5% of the account)",
      not ex.snapshot().positions and ex.s["liquidations"] == 1 and ls["liq"] == 1 and abs(ls["sum"] + 1.0) < 0.001 and 940 < ex.snapshot().equity < 952, f"{ls} {ex.snapshot().equity:.1f}")

# paused, caps, validation, board
bot, ex, feed, alerts = make(pa, [LAD])
bot.command("pause", {})
go(bot, feed, 300)
check("ladder: paused means no orders; the ladder is still scored", ex.s["orders"] == 0 and lstat(bot).get("n") == 1)
r = bot.command("strategy_set", {"id": "s1", "fields": {"risk_pct": 0.9}})
check("a ladder bigger than the per-position cap is refused", r["ok"] is False and "whole trade" in r["msg"], r["msg"])
r = bot.command("strategy_set", {"id": "s1", "fields": {"ladder_adds": 20}})
check("more than 8 re-buys is refused", r["ok"] is False and "0 to 8" in r["msg"], r["msg"])
bd = bot.status["board"]
check("signals board: one row per market with each standard signal and a count of those pointing up and down",
      len(bd) == 1 and bd[0]["symbol"] == SYM and len(bd[0]["rows"]) >= 7 and bd[0]["up"] + bd[0]["down"] <= len(bd[0]["rows"]) and all(v in (-1, 0, 1) for _, v in bd[0]["rows"]), str(bd)[:200])
meta = core.meta()
check("the app is told the ladder's tested presets", [p_["label"].split(",")[0].split(":")[0] for p_ in meta["kinds"]["ladder"]["presets"]]
      == ["Balanced", "Quick TP", "No DCA orders", "Deep ladder", "Small steps", "Small steps"] and all("won" in p_["tested"] for p_ in meta["kinds"]["ladder"]["presets"])
      and [p_["label"].split(":")[0] for p_ in meta["kinds"]["breakout"]["presets"]] == ["Fast", "Medium", "Slow"] and meta["kinds"]["breakout"]["presets_title"] == "Speed"
      and core.validate_settings({**bot.S, "strategies": [core.merge(core.STRATEGY, dict(meta["kinds"]["ladder"]["presets"][0]["fields"], kind="ladder", id="x", name="P", risk_pct=0.3))]}))

# ---------------------------------------------------------------- 9. state survives a restart
bot, ex, feed, alerts = make(px, [dict(DROP, trade=False)])
go(bot, feed, 300)
bot2 = core.Bot(bot.cfg, ex, bot.path, clock=feed.now)
check("restart: settings, signal state and scoreboard come back from disk",
      bot2.S == bot.S and bot2.st["strat"]["s1"]["book"]["pos"] == 1 and bot2.st["strat"]["s1"]["until"] == bot.st["strat"]["s1"]["until"])

sys.exit(0 if ok else 1)
