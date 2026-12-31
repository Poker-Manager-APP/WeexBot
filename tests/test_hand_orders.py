"""Orders placed by hand from the app: Long and Short on any coin, adds and reduces on an open position, margin figures,
and a running ladder taking a hand-made add into its own steps. Run:  python tests/test_hand_orders.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import core, dashboard
from tb.exchange import PaperExchange

BTC, ETH = "BTC/USDT:USDT", "ETH/USDT:USDT"
NAMES = ["Trend, 5 min", "Trend, 15 min", "MACD, 15 min", "Breakout, 15 min", "RSI, 15 min", "Bollinger, 15 min", "Trend, 1 h"]


class Feed:
    def __init__(self):
        self.t, self.px, self.range = 1_800_000_000, {BTC: 60000.0, ETH: 3000.0}, None

    def now(self):
        return self.t

    def closed_candles(self, symbol, tf, limit=300):
        return []

    def last_price(self, symbol):
        return self.px[symbol]

    def contract_size(self, symbol):
        return 0.0001 if symbol == BTC else 0.001

    def price_range(self, symbol, since):
        return self.range

    def top_markets(self, n=10):
        return [{"symbol": f"{c}/USDT:USDT", "coin": c, "volume": v, "last": self.px[f"{c}/USDT:USDT"], "change": 0.0} for c, v in (("BTC", 9e9), ("ETH", 5e9))][:n]


def make(rules=(), mode="paper", votes=(0, 0), unit=0.0015, start=1000.0, guard=None):
    cfg = core.validate(core.merge(core.DEFAULTS, {"mode": mode, "account": {"base_stake_usdt": start}, "fees": {"taker": 0.00055, "maker": 0.00018},
                                                   "guard": {"goal_multiple": 50.0, **(guard or {})}, "strategies": list(rules)}))
    feed = Feed()
    ex = PaperExchange(feed, start_usdt=start, fee=0.00055, slip=0.0002, maker=0.00018, name="WEEX", can_bank=False)
    alerts = []
    bot = core.Bot(cfg, ex, os.path.join(tempfile.mkdtemp(), "s.json"), notify=lambda k, m: alerts.append((k, m)), clock=feed.now)
    sig = {"votes": votes, "unit": unit, "fresh": True}

    def fast(sym, now):
        up, dn = sig["votes"]
        rows = [(n, 1 if i < up else (-1 if i < up + dn else 0)) for i, n in enumerate(NAMES)]
        return {"rows": rows, "up": up, "down": dn, "unit": sig["unit"], "fresh": sig["fresh"]}
    bot._fast = fast
    return bot, ex, feed, alerts, sig


LADDER = {"name": "Signal ladder BTC", "kind": "signal_ladder", "trade": True, "refresh_seconds": 0, "symbol": BTC,
          **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"], "risk_pct": 0.1,
          "dca_one": False, "dca_candle": False}        # these checks count every DCA order resting; one at a time and one buy per candle (the defaults) are in test_dca_one.py and test_dca_candle.py
TREND = {"name": "ETH trend", "kind": "ema_trend", "trade": True, "symbol": ETH, "timeframe": "1d", "leverage": 1.0, "exchange_leverage": 3}


def step(bot, feed, px=None, sym=BTC, minutes=1):
    if px is not None:
        feed.px[sym] = px
    feed.t += 60 * minutes
    bot.step()


def cmd(bot, name, **args):
    return bot.command(name, args)


def pos(ex, sym=BTC):
    hit = [p for p in ex.snapshot().positions if p.symbol == sym]
    return hit[0] if hit else None


ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


# ---- 1. the practice exchange: every kind of hand-placed order
bot, ex, feed, alerts, sig = make()
ex.prepare_symbol(BTC, 10)
r = ex.place_order(BTC, "long", 600.0)
p = pos(ex)
check("market buy: filled at once at the price plus slippage, margin = size / leverage", r["filled"] > 0 and not r["resting"] and p.side == "long"
      and abs(p.entry - 60000 * 1.0002) < 1e-6 and abs(p.margin - p.contracts * 0.0001 * p.entry / 10) < 1e-6, str(p))
r = ex.place_order(BTC, "long", 300.0, "limit", price=59000.0)
rows = ex.open_orders([BTC])
check("limit buy under the price: rests, and shows among the open orders with an id", r["resting"] and r["filled"] == 0 and len(rows) == 1
      and (rows[0]["side"], rows[0]["price"], rows[0]["reduce"], rows[0]["id"]) == ("buy", 59000.0, False, r["id"]), str(rows))
c0 = pos(ex).contracts
feed.px[BTC] = 58990.0
check("the resting limit fills at its own price when the price gets there", pos(ex).contracts > c0 and ex.open_orders([BTC]) == [])
feed.px[BTC] = 60000.0
r = ex.place_order(BTC, "long", 300.0, "limit", price=59000.0, tif="IOC")
check("an IOC limit that cannot fill now is cancelled at once: nothing rests", r["filled"] == 0 and not r["resting"] and ex.open_orders([BTC]) == [])
c0 = pos(ex).contracts
r = ex.place_order(BTC, "long", 300.0, "limit", price=60500.0, tif="FOK")
check("a limit priced through the market fills at once, never worse than its price", r["filled"] > 0 and pos(ex).contracts > c0 and r["price"] <= 60500.0)
try:
    ex.place_order(BTC, "long", 300.0, "limit", price=60500.0, post_only=True)
    refused = False
except ValueError:
    refused = True
check("a post-only limit that would fill at once is refused", refused)
r = ex.place_order(BTC, "long", 300.0, "trigger", trigger=61000.0)
rows = ex.open_orders([BTC])
check("trigger order: waits as a trigger row, not as a limit", r["resting"] and len(rows) == 1 and rows[0]["price"] is None and rows[0]["trigger"] == 61000.0
      and rows[0]["side"] == "buy" and rows[0].get("algo"), str(rows))
c0 = pos(ex).contracts
feed.px[BTC] = 60900.0
same = pos(ex).contracts == c0
feed.px[BTC] = 61010.0
check("the trigger order buys at the market once the price reaches its trigger, not before", same and pos(ex).contracts > c0 and ex.open_orders([BTC]) == [])
feed.px[BTC] = 60000.0
p = pos(ex)
r = ex.place_order(BTC, "long", p.notional / 2, reduce=True, max_contracts=p.contracts / 2)
check("reduce at the market: about half the position is closed", abs(pos(ex).contracts - p.contracts / 2) <= 1 and r["filled"] > 0, f"{pos(ex).contracts} of {p.contracts}")
p = pos(ex)
r = ex.place_order(BTC, "long", 100.0, "limit", price=60600.0, reduce=True)
rows = ex.open_orders([BTC])
check("reduce with a limit above the price: a resting reduce-only sell", r["resting"] and (rows[0]["side"], rows[0]["reduce"], rows[0]["price"]) == ("sell", True, 60600.0), str(rows))
ex.cancel_order(BTC, r["id"])
check("one order can be cancelled by its id", ex.open_orders([BTC]) == [])
try:
    ex.cancel_order(BTC, r["id"])
    gone = False
except ValueError:
    gone = True
check("cancelling it twice says it is no longer open", gone)
ex.reduce_position(pos(ex), pos(ex).contracts)
ex.prepare_symbol(ETH, 5)
ex.place_order(ETH, "short", 500.0, tp=2900.0, sl=3100.0)
rows = ex.open_orders([ETH])
check("take-profit and stop sent with an order sit on the position once it has filled", len(rows) == 2 and {(r["price"], r["trigger"]) for r in rows} == {(2900.0, None), (None, 3100.0)}, str(rows))
ex.cancel_order(ETH, [r for r in rows if r["trigger"]][0]["id"], True)
check("the stop can be cancelled on its own; the take-profit stays", [(r["price"], r["trigger"]) for r in ex.open_orders([ETH])] == [(2900.0, None)])
w0 = ex.s["wallet"]
feed.px[ETH] = 2895.0
check("the take-profit closes the short at its price", pos(ex, ETH) is None and ex.s["wallet"] > w0)

# ---- 2. the Long button on a coin no rule trades: your own position
bot, ex, feed, alerts, sig = make()
step(bot, feed)
s = bot.status
check("status: margin in use and available, and what the exchange's orders can carry", s["margin_used"] == 0 and s["available"] == 1000.0 and s["can_order"]
      and s["order_options"]["tif"] == ["GTC", "IOC", "FOK"] and s["order_options"]["post_only"] is False and s["max_leverage"] == 20, str(s["order_options"]))
check("status: a current price for every listed coin, for the order form", s["prices"].get(BTC) == 60000.0 and s["prices"].get(ETH) == 3000.0, str(s["prices"]))
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=50, leverage=10)
p = pos(ex)
check("Long 50 USDT at 10x: a 500 USDT position at 10x", r["ok"] and p and p.side == "long" and abs(p.notional - 500) < 7 and p.leverage == 10 and abs(p.margin - 50) < 0.7, f"{r} {p}")
check("the answer says what was bought, at what price, with how much of your money", "Open long BTCUSDT filled" in r["msg"] and "margin 50.00 USDT · 10x" in r["msg"], r["msg"])
s = bot.status
check("status: margin in use is the position's margin; available falls by it", abs(s["margin_used"] - p.margin) < 1e-9 and abs(s["available"] - (s["wallet"] - p.margin)) < 1e-9)
check("status: the position is marked as yours (no rule), with its liquidation price", s["positions"][0]["managed"] is None and s["positions"][0]["owner"] is None
      and abs(s["positions"][0]["liq"] - p.entry * (1 - (1 / 10 - 0.005))) < 1e-6, str(s["positions"][0]))
rec = bot.st["hand"].get(f"{BTC}|long")
check("the bot keeps a record of the hand-made entry", rec and len(rec["fills"]) == 1 and abs(rec["fills"][0]["usdt"] - p.notional) < 1 and rec["known"])
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=20, leverage=3)
p2 = pos(ex)
check("adding to an open position uses the position's leverage, whatever the form sent", r["ok"] and p2.leverage == 10 and abs(p2.notional - 700) < 13 and "margin 20.00 USDT · 10x" in r["msg"], f"{r} {p2}")
r = cmd(bot, "order", symbol=BTC, side="short", type="market", margin=20, leverage=10)
check("Short while a long is open is refused: one direction per coin", not r["ok"] and "open long" in r["msg"] and "one side per pair" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=0.5, leverage=10)
check("an order under the smallest size is refused with the size needed", not r["ok"] and "min. order size" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=5000, leverage=2)
check("more margin than is available is refused", not r["ok"] and "insufficient available balance" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=150, leverage=10)
check("an order that would break the one-position cap is refused, naming the limit", not r["ok"] and "2x" in r["msg"] and "Risk control" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=ETH, side="long", type="market", margin=280, leverage=5)
check("an order that would break the all-positions cap is refused", not r["ok"] and "max total position size" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", margin=20, leverage=10)
check("a limit order without a price is refused", not r["ok"] and "needs a price" in r["msg"])
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=20, leverage=10, tp=59000)
check("a take-profit on the wrong side of the entry is refused", not r["ok"] and "above" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol="NOPE/USDT:USDT", side="long", type="market", margin=20, leverage=10)
check("a market the exchange does not list is refused", not r["ok"])
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", margin=20, leverage=10, price=60500, post_only=True)
check("post-only is refused where the exchange has none (WEEX)", not r["ok"] and "Post only is not available" in r["msg"], r["msg"])

# ---- 3. resting orders by hand: limit, trigger, cancel; they show in the app
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", margin=20, leverage=10, price=59000)
step(bot, feed)
o = bot.status["positions"][0]["orders"]
check("a limit add rests and is listed under the position as an add that can be cancelled", r["ok"] and len(o) == 1 and (o[0]["role"], o[0]["price"], o[0]["can_cancel"]) == ("add", 59000.0, True), str(o))
r = cmd(bot, "order_cancel", symbol=BTC, id=o[0]["id"])
step(bot, feed)
check("cancelling it takes it off", r["ok"] and bot.status["positions"][0]["orders"] == [] and ex.open_orders([BTC]) == [], r["msg"])
r = cmd(bot, "order", symbol=ETH, side="short", type="limit", margin=30, leverage=5, price=3100, tp=2900, sl=3200)
step(bot, feed)
oo = bot.status["other_orders"]
check("a limit on a coin with no position is listed too, and can be cancelled", r["ok"] and len(oo) == 1 and (oo[0]["symbol"], oo[0]["side"], oo[0]["price"], oo[0]["can_cancel"]) == (ETH, "sell", 3100.0, True), str(oo))
step(bot, feed, 3101.0, ETH)
step(bot, feed)
pe = pos(ex, ETH)
rec = bot.st["hand"].get(f"{ETH}|short")
check("when it fills, the short opens with its take-profit and stop, and is followed as yours", pe and pe.side == "short" and rec and rec["tp"] == 2900.0 and rec["sl"] == 3200.0, f"{pe} {rec}")
n0 = len(bot.st["trades"])
feed.range = (3090.0, 3205.0)
step(bot, feed, 3201.0, ETH)
step(bot, feed, 3150.0, ETH)
t = bot.st["trades"][-1] if len(bot.st["trades"]) > n0 else {}
check("its stop closes it: filed as a finished trade, placed by hand, stopped out at the stop price", t.get("how") == "stop" and t.get("out") == 3200.0 and t.get("rule") == "Manual"
      and t.get("usdt", 0) < 0 and t.get("dir") == -1 and t.get("hand"), str(t))
feed.range = None
r = cmd(bot, "order", symbol=ETH, side="long", type="trigger", margin=30, leverage=5, trigger=3300)
step(bot, feed)
oo = bot.status["other_orders"]
check("a trigger order waits with its trigger price", r["ok"] and len(oo) == 1 and oo[0]["trigger"] == 3300.0 and oo[0]["price"] is None, str(oo))
r = cmd(bot, "order_cancel", symbol=ETH, id=oo[0]["id"])
check("and can be cancelled", r["ok"] and ex.open_orders([ETH]) == [])
r = cmd(bot, "order", symbol=ETH, side="long", type="trigger", margin=30, leverage=5, trigger=2900)
check("a trigger buy under the price is refused, pointing to a limit order instead", not r["ok"] and "above" in r["msg"] and "limit order" in r["msg"] and ex.open_orders([ETH]) == [], r["msg"])
r = cmd(bot, "order", symbol=ETH, side="short", type="trigger", margin=30, leverage=5, trigger=3300)
check("a trigger sell above the price is refused the same way", not r["ok"] and "below" in r["msg"] and ex.open_orders([ETH]) == [], r["msg"])

# ---- 4. reduce and close by hand
p = pos(ex)
r = cmd(bot, "order", symbol=BTC, side="long", type="market", reduce=True, size=p.notional / 2)
p2 = pos(ex)
check("Reduce half at the market: half stays open, the answer gives the result of the part closed", r["ok"] and abs(p2.contracts - p.contracts / 2) <= 1 and "still open" in r["msg"] and "Realized PNL" in r["msg"], r["msg"])
rec = bot.st["hand"][f"{BTC}|long"]
check("the part closed is kept for the trade's final result", rec["banked"] != 0 and abs(rec["qty"] - p2.contracts * 0.0001) < 1e-9)
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", reduce=True, size=100, price=60900)
step(bot, feed)
o = bot.status["positions"][0]["orders"]
check("Reduce with a limit above the price: a resting order that closes part of it", r["ok"] and len(o) == 1 and (o[0]["role"], o[0]["price"], o[0]["reduce"]) == ("target", 60900.0, True), str(o))
cmd(bot, "order_cancel", symbol=BTC, id=o[0]["id"])
n0 = len(bot.st["trades"])
feed.px[BTC] = 60600.0
r = cmd(bot, "close", symbol=BTC, side="long")
t = bot.st["trades"][-1]
check("Close: the position is filed as closed by hand, with both hand-made entries and their prices", r["ok"] and len(bot.st["trades"]) == n0 + 1 and t["how"] == "closed by hand"
      and t["entries"] == 2 and len(t["fills"]) == 2 and t["rule"] == "Manual" and t["live"], str(t))
check("its result counts the half closed earlier and the fees", t["usdt"] > 0 and t["fees"] > 0 and abs(t["out"] - 60600.0) < 1e-6, str(t))
check("nothing is left behind", pos(ex) is None and bot.st["hand"] == {})
step(bot, feed)
check("the Log's list of finished trades carries it", bot.status["trades"][-1]["id"] == t["id"])

# ---- 5. a running signal ladder takes a hand-made add into its steps
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0))
step(bot, feed)
step(bot, feed)
lad = bot.st["strat"][bot.S["strategies"][0]["id"]]["lad"]
p = pos(ex)
tp0, n_adds, levels0 = lad["tp"], len(lad["levels"]), list(lad["levels"])
check("a ladder is running with its target and four re-entries resting", lad["live"] and len(ex.open_orders([BTC])) == 5 and bot.status["positions"][0]["managed"] == "ladder")
feed.px[BTC] = 59800.0
budget0 = lad["budget"]
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=10, leverage=3)
check("an add by hand on the ladder's coin goes through at the ladder's leverage and says the ladder takes it in", r["ok"] and "It joined 'Signal ladder BTC'" in r["msg"]
      and f"· {lad['L']}x)" in r["msg"], r["msg"])
check("the ladder holds one more entry, placed right after the ones already filled", len(lad["sizes"]) == n_adds + 2 and lad["tags"][1] == "hand" and abs(lad["levels"][0] - 59800 * 1.0002) < 1e-6
      and lad["levels"][1:] == levels0, str(lad["levels"]))
check("the money set aside grows by the margin of the add", abs(lad["budget"] - budget0 - 10) < 0.7, f"{lad['budget']} from {budget0}")
step(bot, feed, minutes=1)
p2 = pos(ex)
rows = ex.open_orders([BTC])
tg = [o for o in rows if o["reduce"]]
check("at the next check the target moves to the new average, for the whole position", lad["rungs"] == 2 and len(tg) == 1 and abs(tg[0]["price"] - p2.entry * (1 + lad["tpf"])) < 1e-6
      and tg[0]["price"] < tp0 and abs(tg[0]["qty"] - p2.contracts * 0.0001) < 1e-9, f"{tg} {p2}")
check("its own four re-entries still rest at their prices", sorted(o["price"] for o in rows if not o["reduce"]) == sorted(levels0), str(rows))
check("the add is recorded among the ladder's fills as made by hand", len(lad["fills"]) == 2 and lad["fills"][1].get("hand") and abs(lad["fills"][1]["price"] - 59800 * 1.0002) < 1e-6)
check("the app's row shows the entries the ladder now has", bot.status["strategies"][0]["lad"]["rungs"] == 2 and len(bot.status["strategies"][0]["lad"]["sizes"]) == n_adds + 2)
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=5, leverage=10, tp=61000)
check("take-profit or stop on a ladder's coin is refused: the ladder sets the target", not r["ok"] and "sets the TP itself" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="short", type="market", margin=5, leverage=10)
check("the other direction is refused while the ladder is open", not r["ok"])
# a re-entry of the ladder itself fills after the add: counted as the next entry, not confused with the add
step(bot, feed, levels0[0] - 5)
step(bot, feed)
check("the ladder's own first re-entry fills next and is counted after the add", lad["rungs"] == 3 and len(lad["fills"]) == 3 and not lad["fills"][2].get("hand")
      and abs(lad["fills"][2]["price"] - levels0[0]) < 1e-6, str(lad["fills"]))
# a limit add by hand becomes one of the ladder's re-entries
mid = (levels0[1] + levels0[2]) / 2
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", margin=8, leverage=10, price=mid)
check("a limit add that waits becomes a re-entry of the ladder, between the two it sits between", r["ok"] and "as a DCA order" in r["msg"] and lad["tags"].count("limit") == 1
      and lad["levels"][lad["tags"].index("limit") - 1] == mid and lad["levels"] == sorted(lad["levels"], reverse=True), str(lad["levels"]))
step(bot, feed)
rows = [o for o in ex.open_orders([BTC]) if not o["reduce"]]
check("the bot puts it on the exchange with the ladder's other re-entries", len(rows) == 4 and any(abs(o["price"] - mid) < 1e-6 for o in rows), str(rows))
step(bot, feed)
hit = [o for o in bot.status["positions"][0]["orders"] if o["role"] == "re-entry" and abs(o["price"] - mid) < 1e-6]
tgt = [o for o in bot.status["positions"][0]["orders"] if o["role"] == "target"][0]
check("the app marks re-entries as cancellable and the ladder's target as not", hit and hit[0]["can_cancel"] and not tgt["can_cancel"])
r = cmd(bot, "order_cancel", symbol=BTC, id=tgt["id"])
check("cancelling the ladder's target is refused", not r["ok"] and "own TP order" in r["msg"])
r = cmd(bot, "order_cancel", symbol=BTC, id=hit[0]["id"])
step(bot, feed)
step(bot, feed)
check("cancelling the hand-made re-entry removes it from the exchange and from the ladder's plan, so it is not placed again", r["ok"] and "limit" not in lad["tags"]
      and not any(abs(o["price"] - mid) < 1e-6 for o in ex.open_orders([BTC])), str(lad["levels"]))
# reduce by hand on a ladder: the ladder carries on with the smaller position and does not buy it back
p = pos(ex)
n_rest = len([o for o in ex.open_orders([BTC]) if not o["reduce"]])
r = cmd(bot, "order", symbol=BTC, side="long", type="market", reduce=True, size=p.notional * 0.4)
step(bot, feed)
step(bot, feed)
p2 = pos(ex)
rows = ex.open_orders([BTC])
check("a reduce by hand: the position is smaller, the target covers what is left, no re-entry is added or re-bought",
      r["ok"] and abs(p2.contracts / p.contracts - 0.6) < 0.02 and lad["rungs"] == 3 and len([o for o in rows if not o["reduce"]]) == n_rest
      and abs([o for o in rows if o["reduce"]][0]["qty"] - p2.contracts * 0.0001) < 1e-9 and lad.get("banked", 0) != 0, f"{p2.contracts}/{p.contracts} {lad['rungs']} {rows}")
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", reduce=True, size=50, price=61000)
check("a waiting limit close on a ladder is accepted: it is your order, next to the ladder's own TP", r["ok"] and "limit order placed" in r["msg"], r["msg"])
banked = lad["banked"]
n0 = len(bot.st["trades"])
tp = [o for o in ex.open_orders([BTC]) if o["reduce"]][0]["price"]
feed.range = (tp - 300, tp + 10)
step(bot, feed, tp + 5)
step(bot, feed)
t = bot.st["trades"][-1]
check("the ladder ends at its target: its record has the hand-made add among the entries and counts the part closed by hand",
      len(bot.st["trades"]) == n0 + 1 and t["how"] == "target" and t["entries"] == 3 and len(t["fills"]) == 3 and t["fills"][1].get("hand")
      and t["rule"] == "Signal ladder BTC" and abs(t["budget"] - lad["budget"]) < 1e-6, str(t))
check("nothing of it is filed as placed by hand", bot.st["hand"] == {} and not any(x.get("hand") for x in bot.st["trades"]))
feed.range = None

# ---- 6. a short ladder takes an add too, and a hand position blocks a new ladder from starting
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 5))
step(bot, feed)
step(bot, feed)
lad = bot.st["strat"][bot.S["strategies"][0]["id"]]["lad"]
feed.px[BTC] = 60150.0
r = cmd(bot, "order", symbol=BTC, side="short", type="market", margin=10, leverage=10)
step(bot, feed)
p = pos(ex)
tg = [o for o in ex.open_orders([BTC]) if o["reduce"]]
check("short ladder: the add is taken in and the target (a buy below) follows the new average", r["ok"] and lad["dir"] == -1 and lad["rungs"] == 2
      and abs(tg[0]["price"] - p.entry * (1 - lad["tpf"])) < 1e-6 and tg[0]["side"] == "buy", f"{r} {tg}")
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0))
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=30, leverage=5)
sig["votes"] = (6, 0)
step(bot, feed)
step(bot, feed)
row = bot.status["strategies"][0]
check("your own position on a coin keeps its ladder rule from starting on top of it, and the card says why", row["lad"] is None and "already open" in (row["block"] or ""), str(row["block"]))
check("it stays yours: not handed to the ladder", bot.status["positions"][0]["managed"] is None and f"{BTC}|long" in bot.st["hand"])
r = cmd(bot, "close", symbol=BTC, side="long")
check("closing your own position leaves the rule trading (it was not the rule's position)", r["ok"] and bot.S["strategies"][0]["trade"] is True and "auto-trade is now off" not in r["msg"], r["msg"])

# ---- 7. an ordinary rule stands aside from a position opened by hand on its coin
bot, ex, feed, alerts, sig = make([TREND])
ss = bot._ss(bot.S["strategies"][0])
ss.update(ready=True, target=0, checked=feed.t + 10 ** 9)          # the rule's signal says flat
bot._signal = lambda s, ss_, now: True
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=100, leverage=3)
feed.t += 30
for _ in range(3):
    step(bot, feed, sym=ETH)
check("a flat signal does not close a position you opened by hand on that coin", pos(ex, ETH) is not None and any("stands aside" in e["msg"] for e in bot.st["events"]))
ss["target"] = 1
step(bot, feed, sym=ETH)
c0 = pos(ex, ETH).contracts
step(bot, feed, sym=ETH)
check("and a long signal does not add to it or take it over", pos(ex, ETH).contracts == c0 and not ss.get("live") and bot.status["positions"][0]["managed"] is None)
cmd(bot, "close", symbol=ETH, side="long")
feed.t += 60
step(bot, feed, sym=ETH)
step(bot, feed, sym=ETH)
p = pos(ex, ETH)
check("once it is closed the rule trades its own signal again", p is not None and ss.get("live") == 1 and bot.status["positions"][0]["managed"] == "rule"
      and bot.status["positions"][0]["owner"] == "ETH trend", str(bot.status["positions"]))
r = cmd(bot, "order", symbol=ETH, side="long", type="market", margin=20, leverage=3)
check("an add by hand to a rule's own position is allowed and the answer says the rule closes all of it", r["ok"] and "ETH trend" in r["msg"], r["msg"])

# ---- 8. a position opened on the exchange itself (not through the app) is followed the same way
bot, ex, feed, alerts, sig = make()
ex.prepare_symbol(BTC, 5)
ex.open_position(BTC, "short", 400.0)
step(bot, feed)
rec = bot.st["hand"].get(f"{BTC}|short")
check("a position the bot did not place is followed as yours", rec is not None and rec["known"] is False and bot.status["positions"][0]["managed"] is None)
n0 = len(bot.st["trades"])
ex.reduce_position(pos(ex), pos(ex).contracts)
step(bot, feed, 59500.0)
t = bot.st["trades"][-1]
check("when it disappears it is filed as closed outside the bot, with no made-up entry prices", len(bot.st["trades"]) == n0 + 1 and t["how"] == "closed outside the bot"
      and t["fills"] == [] and t["entries"] == 1 and t["first"] is not None, str(t))

# ---- 9. modes and guards
bot, ex, feed, alerts, sig = make(mode="dry_run")
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=50, leverage=10)
check("dry run: a hand order is refused, nothing is sent", not r["ok"] and "read-only" in r["msg"] and pos(ex) is None)
check("dry run: the app is told orders cannot be placed", bot.status.get("can_order") is False or (bot.step() and bot.status["can_order"] is False))
bot, ex, feed, alerts, sig = make(guard={"foreign_positions": "ignore"})
step(bot, feed)
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=300, leverage=10)
check("with the size caps set to ignore, a hand order may go over them", r["ok"] and pos(ex).notional > 2500, r["msg"])
bot, ex, feed, alerts, sig = make()
bot.S["paused"] = True
step(bot, feed)
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=50, leverage=10)
check("paused: the rules rest, but your own order still goes through", r["ok"] and pos(ex) is not None)
bot.st["bank_job"] = {"reason": "manual", "stage": "flatten", "started": feed.t, "amount": None, "last_try": feed.t, "errors": 0}
r = cmd(bot, "order", symbol=ETH, side="long", type="market", margin=50, leverage=5)
check("while a cash-out is running, hand orders wait", not r["ok"] and "take profit" in r["msg"])
check("the app's command list carries the two new commands", {"order", "order_cancel"} <= dashboard.COMMANDS)

# ---- 9. the Log's result of a hand-placed trade against what the practice wallet really gained
bot, ex, feed, alerts, sig = make([], start=10000.0)
w0 = ex.snapshot().wallet
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=300, leverage=5)
step(bot, feed)
step(bot, feed, 3021.0, ETH)
cmd(bot, "order", symbol=ETH, side="long", type="market", reduce=True, size=pos(ex, ETH).notional / 2)
step(bot, feed)
cmd(bot, "close", symbol=ETH, side="long")
step(bot, feed)
t, gain = bot.st["trades"][-1], ex.snapshot().wallet - w0
check("the logged result of a hand trade (entry, a part closed, the rest closed) is the wallet's gain to within a few cents",
      t.get("hand") and gain > 0 and abs(t["usdt"] - gain) < 0.05, f"logged {t.get('usdt')}, wallet {gain}")

# ---- 10. "100%" in the Close form closes the whole position even if the price moved after the form was opened
bot, ex, feed, alerts, sig = make([], start=10000.0)
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=300, leverage=5)
step(bot, feed)
stale = pos(ex, ETH).notional
step(bot, feed, 3090.0, ETH)                      # +3% since the amount was filled in
r = cmd(bot, "order", symbol=ETH, side="long", type="market", reduce=True, size=stale, all=True)
step(bot, feed)
check("Close at 100% closes all of it after a price move, leaving nothing behind", r["ok"] and pos(ex, ETH) is None and bot.st["hand"] == {} and bot.st["trades"][-1]["how"] == "closed by hand", r["msg"])
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=300, leverage=5)
step(bot, feed)
stale = pos(ex, ETH).notional
step(bot, feed, 3190.0, ETH)
r = cmd(bot, "order", symbol=ETH, side="long", type="market", reduce=True, size=stale)
check("the same amount without the 100% mark is a partial close, as typed", r["ok"] and pos(ex, ETH) is not None and "still open" in r["msg"], r["msg"])

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
