"""Reverse when the signals turn: an open trade that is far enough in profit after fees is closed at market when the fast
signals agree on the other side, and the other side then opens the normal way. Run:  python tests/test_reverse.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # the same practice harness: make, step, cmd, pos, check, LADDER
from tb import core                                                             # noqa: E402

REV = {**LADDER, "flip_on": True, "flip_min_usdt": 2.0}                           # 10% margin budget at 10x on 10,000: orders of 2,000 USDT


def orders(ex, sym=BTC):
    return ex.open_orders([sym])


def row(bot, i=0):
    return bot.status["strategies"][i]


def lad_of(bot):
    for v in bot.st["strat"].values():
        if v.get("lad"):
            return v["lad"]
    return None


def opened(votes=(5, 0), rule=None, **kw):
    bot, ex, feed, alerts, sig = make([rule or REV], votes=votes, start=10000.0, **kw)
    step(bot, feed); step(bot, feed)
    return bot, ex, feed, alerts, sig


# ---- 1. off (as every strategy starts): the signals turning does nothing to an open trade
bot, ex, feed, alerts, sig = opened(rule=LADDER)
e = pos(ex).entry
sig["votes"] = (0, 5)
step(bot, feed, e * 1.004); step(bot, feed)
check("off by default: a long in profit stays open when the signals turn down", core.STRATEGY["flip_on"] is False and pos(ex) is not None and pos(ex).side == "long"
      and len(orders(ex)) == 5 and row(bot)["flip"] is None)

# ---- 2. on: the profit after fees decides
bot, ex, feed, alerts, sig = opened()
p0 = pos(ex)
e, first = p0.entry, p0.notional
w0 = ex.snapshot().wallet
check("a long opens with the first order (2,000 USDT) and its TP and DCA orders", p0.side == "long" and abs(first - 2000) < 5 and len(orders(ex)) == 5, f"{first:.0f}")
sig["votes"] = (0, 5)                                                             # 5 of 7 now point down
step(bot, feed)
f = row(bot)["flip"]
check("signals turned, trade not in profit: it stays open, and the card says why", pos(ex).side == "long" and f and f["dir"] == -1 and f["votes"] == 5
      and "not above 2.00" in f["why"] and f["pnl"] < 0, str(f))
step(bot, feed, e * 1.002)                                                        # +0.2%: 4 USDT before fees, about 1 after
f = row(bot)["flip"]
check("in profit before fees but not after them: no reversal", pos(ex).side == "long" and 0 < f["pnl"] < 2 and 2000 * 0.002 > 2, f"{f['pnl']:.2f}")
est = core.Bot._sl_pnl(lad_of(bot), e * 1.003, bot.cost_side)
n_tr = len(bot.st["trades"])
step(bot, feed, e * 1.003)                                                        # +0.3%: 6 USDT before fees, about 3 after
t = bot.st["trades"][-1]
check("profit after fees above the minimum: the long is closed at market and its orders are cancelled",
      pos(ex) is None and orders(ex) == [] and len(bot.st["trades"]) == n_tr + 1 and lad_of(bot) is None)
check("it is filed as reversed, at the profit that was estimated", t["how"] == "reversed" and t["live"] and abs(t["usdt"] - est) < 1e-6 and t["usdt"] > 2, f"{t['usdt']:.3f} vs {est:.3f}")
gain = ex.snapshot().wallet - w0 - first * 0.00055                               # what the wallet made on the trade, entry fee included
check("the wallet made at least that much (the estimate counts the taker fee both ways and a slippage allowance)", gain > 2 and 0 <= gain - t["usdt"] < 1.5, f"{gain:.3f} vs {t['usdt']:.3f}")
check("an alert says what happened", any("the signals turned (5/7 signals down)" in m and "in profit after fees" in m for k, m in alerts), str(alerts[-2:])[:300])
step(bot, feed); step(bot, feed)
p1 = pos(ex)
check("the short then opens the normal way: the first order's amount, with its TP and DCA orders",
      p1 is not None and p1.side == "short" and abs(p1.notional / first - 1) < 0.01 and len(orders(ex)) == 5 and lad_of(bot)["dir"] == -1, f"{p1 and p1.notional}")
sig["votes"] = (5, 0)                                                             # the signals flick back up at once
step(bot, feed); step(bot, feed)
check("signals flick back while the new short is not in profit: nothing happens", pos(ex).side == "short" and "not above" in row(bot)["flip"]["why"])
step(bot, feed, pos(ex).entry * 0.997); step(bot, feed)                           # the short is 0.3% in profit, and longs are in their cooldown
check("in profit, but a new long is still in its same-side cooldown: no reversal", pos(ex).side == "short" and "cooldown" in row(bot)["flip"]["why"], str(row(bot)["flip"]))

# ---- 3. only when the bot would open that side anyway
bot, ex, feed, alerts, sig = opened()
e = pos(ex).entry
sig["votes"] = (0, 4)                                                             # one signal short of the 5 it takes to open
step(bot, feed, e * 1.004); step(bot, feed)
check("4 of 7 down where 5 must agree: no reversal", pos(ex).side == "long" and row(bot)["flip"] is None)
bot, ex, feed, alerts, sig = opened(rule={**REV, "long_only": True})
e = pos(ex).entry
sig["votes"] = (0, 5)
step(bot, feed, e * 1.004); step(bot, feed)
check("Long only: the bot opens no shorts, so a long is never reversed", pos(ex).side == "long" and row(bot)["flip"] is None)
bot, ex, feed, alerts, sig = opened()
e = pos(ex).entry
sig["votes"], sig["fresh"] = (0, 5), False
step(bot, feed, e * 1.004); step(bot, feed)
check("market data not current: no reversal", pos(ex).side == "long" and "not current" in row(bot)["flip"]["why"])
sig["fresh"] = True
cmd(bot, "pause")
step(bot, feed); step(bot, feed)
check("strategies paused: no reversal", pos(ex).side == "long")
cmd(bot, "resume")
cmd(bot, "bot_off")
step(bot, feed); step(bot, feed)
check("bot off: no reversal", pos(ex).side == "long")
cmd(bot, "bot_on")
step(bot, feed)
check("on again: it reverses", pos(ex) is None and bot.st["trades"][-1]["how"] == "reversed")
bot, ex, feed, alerts, sig = opened()                                             # limits: 2x the account = 20,000 USDT
e = pos(ex).entry
ex.prepare_symbol(ETH, 5)
ex.open_position(ETH, "long", 15000.0)                                            # a manual position takes most of the room
sig["votes"] = (0, 5)
step(bot, feed, e * 1.004); step(bot, feed)
check("the new trade would not fit under the position limits: no reversal", pos(ex).side == "long" and "does not fit" in row(bot)["flip"]["why"], str(row(bot)["flip"]))
bot, ex, feed, alerts, sig = opened(rule={**REV, "min_buy_pct": 0.52})
check("(with a buy-pressure filter and no market feed the strategy opens nothing at all)", pos(ex) is None)

# the same-side cooldown counts for the side it would open
bot, ex, feed, alerts, sig = opened(votes=(0, 5))
tp = lad_of(bot)["tp"]
step(bot, feed, tp * 0.999); step(bot, feed)                                      # the short closes at its TP: shorts now wait 60 minutes
check("(a short closed at its TP)", pos(ex) is None and bot.st["trades"][-1]["how"] == "target")
sig["votes"] = (5, 0)
step(bot, feed); step(bot, feed)
e = pos(ex).entry
check("(the other side, a long, opens right away)", pos(ex).side == "long")
sig["votes"] = (0, 5)
step(bot, feed, e * 1.004); step(bot, feed)
check("long in profit, signals down, but shorts are in their cooldown: no reversal", pos(ex).side == "long" and "cooldown" in row(bot)["flip"]["why"], str(row(bot)["flip"]))
step(bot, feed, minutes=61)
check("once the cooldown has passed it reverses", pos(ex) is None and bot.st["trades"][-1]["how"] == "reversed")
step(bot, feed); step(bot, feed)
check("... into a short", pos(ex) is not None and pos(ex).side == "short")

# ---- 4. a trade that took DCA orders reverses on its whole profit, and the new side starts at the first order's amount
bot, ex, feed, alerts, sig = opened()
p0 = pos(ex)
lv = lad_of(bot)["levels"]
step(bot, feed, lv[0] * 0.999); step(bot, feed)                                   # DCA order 1 fills
p1 = pos(ex)
check("(DCA order 1 filled: the position doubled)", abs(p1.notional / p0.notional - 2) < 0.03 and lad_of(bot)["rungs"] == 2)
sig["votes"] = (0, 5)
step(bot, feed, p1.entry * 1.001); step(bot, feed)
check("back above the avg. entry price, but under the minimum after fees on both orders: no reversal", pos(ex).side == "long" and row(bot)["flip"]["pnl"] < 2, str(row(bot)["flip"]))
step(bot, feed, p1.entry * 1.004)
check("far enough above it: reversed", pos(ex) is None and bot.st["trades"][-1]["how"] == "reversed" and bot.st["trades"][-1]["entries"] == 2 and bot.st["trades"][-1]["usdt"] > 2)
step(bot, feed); step(bot, feed)
check("the short starts at the first order's amount, not at the size of the trade that was closed", abs(pos(ex).notional / p0.notional - 1) < 0.02, f"{pos(ex).notional:.0f} vs {p0.notional:.0f}")

# a short reverses into a long the same way
bot, ex, feed, alerts, sig = opened(votes=(0, 5))
e = pos(ex).entry
sig["votes"] = (5, 0)
step(bot, feed, e * 0.999); step(bot, feed)
check("short 0.1% in profit before fees: no reversal", pos(ex).side == "short" and "not above" in row(bot)["flip"]["why"])
step(bot, feed, e * 0.996)
check("short 0.4% in profit: reversed", pos(ex) is None and bot.st["trades"][-1]["how"] == "reversed" and bot.st["trades"][-1]["dir"] == -1 and bot.st["trades"][-1]["usdt"] > 2)
step(bot, feed); step(bot, feed)
check("... into a long", pos(ex).side == "long" and len(orders(ex)) == 5)

# ---- 5. the settings
bot, ex, feed, alerts, sig = opened()
sid, e = bot.S["strategies"][0]["id"], pos(ex).entry
r = cmd(bot, "strategy_set", id=sid, fields={"flip_min_usdt": 50.0})
step(bot, feed)
check("changing the minimum keeps the open trade with the strategy, and the change is confirmed in words",
      r["ok"] and "Min. profit to reverse (USDT): 50" in r["msg"] and bot.status["positions"][0]["owner"] == "Signal ladder BTC" and len(orders(ex)) == 5, r["msg"])
sig["votes"] = (0, 5)
step(bot, feed, e * 1.004); step(bot, feed)
check("the new minimum (50 USDT) applies: about 5 USDT of profit does not reverse", pos(ex).side == "long" and "not above 50.00" in row(bot)["flip"]["why"])
r = cmd(bot, "strategy_set", id=sid, fields={"flip_on": False})
step(bot, feed)
check("switching it off keeps the trade too, and stops the reversing", r["ok"] and "Reverse when the signals turn: Off" in r["msg"] and pos(ex).side == "long" and row(bot)["flip"] is None, r["msg"])
r = cmd(bot, "strategy_set", id=sid, fields={"flip_on": True, "flip_min_usdt": 0.0})
step(bot, feed)
check("a minimum of 0: any profit after fees reverses", r["ok"] and pos(ex) is None and bot.st["trades"][-1]["how"] == "reversed" and bot.st["trades"][-1]["usdt"] > 0, r["msg"])
r = cmd(bot, "strategy_set", id=sid, fields={"flip_min_usdt": -1.0})
check("a minimum below 0 is refused", not r["ok"] and "cannot be below 0" in r["msg"], r["msg"])
m = core.meta()
check("both settings are on the signal ladder's form, with a sentence each", {"flip_on", "flip_min_usdt"} <= set(m["kinds"]["signal_ladder"]["fields"])
      and m["fields"]["flip_on"]["type"] == "bool" and "after fees" in m["fields"]["flip_min_usdt"]["hint"])

# ---- 6. signals only: the same on the bot's own books; manual positions are never reversed
bot, ex, feed, alerts, sig = opened(rule={**REV, "trade": False})
lad = lad_of(bot)
check("(signals only: a long on the books, no orders)", lad is not None and not lad["live"] and pos(ex) is None)
sig["votes"] = (0, 5)
step(bot, feed, lad["avg"] * 1.004)
check("signals only: reversed on the books", bot.st["trades"][-1]["how"] == "reversed" and not bot.st["trades"][-1]["live"] and lad_of(bot) is None and pos(ex) is None)
step(bot, feed); step(bot, feed)
check("... and the short is on the books next", lad_of(bot) is not None and lad_of(bot)["dir"] == -1 and not lad_of(bot)["live"] and pos(ex) is None)
bot, ex, feed, alerts, sig = make([REV], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=bot.status["positions"][0]["plan"]["tp"])
step(bot, feed)
e = pos(ex).entry
sig["votes"] = (0, 5)
step(bot, feed, e * 1.01); step(bot, feed)
check("a Manual + DCA position is not reversed, whatever the pair's strategy is set to", pos(ex).side == "long" and bot.status["positions"][0]["owner"] == "Manual + DCA")
bot, ex, feed, alerts, sig = make([REV], votes=(0, 0), start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
e = pos(ex).entry
sig["votes"] = (0, 5)
step(bot, feed, e * 1.01); step(bot, feed)
check("a Manual position is not reversed either, and the strategy opens nothing on the pair while it is there",
      pos(ex).side == "long" and bot.status["positions"][0]["owner"] is None and lad_of(bot) is None)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
