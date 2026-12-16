"""An order the exchange will not take (WEEX: BadRequest -1140 on the TP order). It must not stop the trade's other orders,
the close at the TP, or the following checks, and the alert must name the order. Run:  python tests/test_refused.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # the same practice harness: make, step, cmd, pos, check, LADDER
from tb import core                                                             # noqa: E402

U = 0.005                                                                         # 1 unit = 0.5%: TP 4 units = 2%, DCA step 2%


class BadRequest(Exception):
    pass


def orders(ex, sym=BTC):
    return ex.open_orders([sym])


def lad_of(bot):
    for v in bot.st["strat"].values():
        if v.get("lad"):
            return v["lad"]
    return None


def refusing(ex, what="tp", only=None):
    """Makes the practice exchange refuse the TP order (or one DCA order) the way WEEX did. Returns the call counter and a switch."""
    state = {"on": True, "n": 0}
    real_tp, real_limit = ex.set_take_profit, ex.place_limit

    def tp(p, price):
        state["n"] += 1
        if state["on"] and what == "tp":
            raise BadRequest('weex {"code":-1140,"msg":"Parameter validation failed."}')
        return real_tp(p, price)

    def limit(sym, side, usdt, price):
        if state["on"] and what == "dca" and abs(price / only - 1) < 1e-6:
            state["n"] += 1
            raise BadRequest('weex {"code":-1140,"msg":"Parameter validation failed."}')
        return real_limit(sym, side, usdt, price)

    ex.set_take_profit, ex.place_limit = tp, limit
    return state


# ---- 1. the TP order is refused: everything else still happens
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), unit=U, start=10000.0)
st = refusing(ex)
step(bot, feed); step(bot, feed)
p, lad = pos(ex), lad_of(bot)
oo = orders(ex)
check("the position opens and its four DCA orders are placed although the TP order was refused",
      p is not None and len([o for o in oo if o["side"] == "buy"]) == 4 and not [o for o in oo if o["side"] == "sell"], str([(o["side"], o["price"]) for o in oo]))
msg = " ".join(m for k, m in alerts if "did not take" in m)
check("the alert names the order and gives the exchange's answer", "did not take the TP order (close long" in msg and "reduce-only limit" in msg and "-1140" in msg
      and f"{p.entry * 1.02:,.6g}" in msg and "The other orders are placed" in msg and "closes this trade at market price when the price reaches the TP" in msg, msg[:400])
check("the strategy is not in an error loop: no error on its card, the trade is still its own", bot.status["strategies"][0].get("err") is None
      and bot.status["positions"][0]["owner"] == "Signal ladder BTC" and lad["tp_missing"] and abs(lad["tp_missing"]["price"] / (p.entry * 1.02) - 1) < 1e-9)
check("the TP on file is the one from the entry price the exchange gave", abs(lad["tp"] / (p.entry * 1.02) - 1) < 1e-9)
ids, n0, a0 = sorted(o["id"] for o in oo), st["n"], len(alerts)
ex.place_order(BTC, "long", 500.0, kind="limit", price=p.entry * 1.015, reduce=True)      # your own close order, placed on the exchange
mine = [o["id"] for o in orders(ex) if o["id"] not in ids]
step(bot, feed, minutes=0.5); step(bot, feed, minutes=0.5); step(bot, feed, minutes=0.5)
now_ids = [o["id"] for o in orders(ex)]
check("the following checks leave every order alone, your own close order included", len(mine) == 1 and mine[0] in now_ids and all(i in now_ids for i in ids), str(now_ids))
check("... and do not resend the TP order at every check", st["n"] == n0, f"{st['n']} vs {n0}")
step(bot, feed, minutes=1.5)
check("it is tried again after 2 minutes, without a second alert", st["n"] == n0 + 1 and len([1 for k, m in alerts[a0:] if "did not take" in m]) == 0, f"{st['n']}")
check("the retry does not touch the DCA orders or your own order", all(i in [o["id"] for o in orders(ex)] for i in ids + mine))
step(bot, feed, p.entry * 1.021)                                                  # the price passes the TP
t = bot.st["trades"][-1]
check("the price reaches the TP: the bot closes the trade at market and removes every order", pos(ex) is None and orders(ex) == [] and t["how"] == "target" and t["usdt"] > 0
      and lad_of(bot) is None, str(t)[:160])

# ---- 2. the exchange takes the order at a later try
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), unit=U, start=10000.0)
st = refusing(ex)
step(bot, feed); step(bot, feed)
p = pos(ex)
ids = sorted(o["id"] for o in orders(ex))
st["on"] = False
step(bot, feed, minutes=1); step(bot, feed, minutes=1.2)
oo = orders(ex)
sells = [o for o in oo if o["side"] == "sell"]
check("accepted at the next try: the TP order is on the exchange at the right price, the DCA orders untouched",
      len(sells) == 1 and abs(sells[0]["price"] / (p.entry * 1.02) - 1) < 3e-4 and all(i in [o["id"] for o in oo] for i in ids) and len(oo) == 5, str([(o["side"], o["price"]) for o in oo]))
check("the alert says it is on now, and the record of the gap is gone", any("TP order for BTCUSDT is on" in m for k, m in alerts) and not lad_of(bot).get("tp_missing")
      and "retry_at" not in lad_of(bot))
n1 = st["n"]
step(bot, feed, minutes=3); step(bot, feed, minutes=3)
check("after that nothing is sent again", st["n"] == n1 and len(orders(ex)) == 5)

# ---- 3. refused, then a DCA order fills: the orders are redone for the larger position, the exit still works
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), unit=U, start=10000.0)
st = refusing(ex)
step(bot, feed); step(bot, feed)
p0 = pos(ex)
lv = lad_of(bot)["levels"]
step(bot, feed, lv[0] * 0.999); step(bot, feed)
p1 = pos(ex)
check("a DCA order fills while the TP order is still refused: the fill is counted and three DCA orders remain",
      abs(p1.notional / p0.notional - 2) < 0.05 and lad_of(bot)["rungs"] == 2 and len([o for o in orders(ex) if o["side"] == "buy"]) == 3
      and abs(lad_of(bot)["tp"] / (p1.entry * 1.02) - 1) < 1e-9)
step(bot, feed, p1.entry * 1.021)
check("the price reaches the new TP: closed at market, in profit", pos(ex) is None and orders(ex) == [] and bot.st["trades"][-1]["how"] == "target"
      and bot.st["trades"][-1]["entries"] == 2 and bot.st["trades"][-1]["usdt"] > 0)

# ---- 4. the price is already past the TP at the first check after the entry
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), unit=U, start=10000.0)
st = refusing(ex)
step(bot, feed)
e = pos(ex).entry
step(bot, feed, e * 1.03)
check("refused with the price already past the TP: closed at market in that same check", pos(ex) is None and orders(ex) == [] and bot.st["trades"][-1]["how"] == "target")

# ---- 5. a DCA order is refused: the TP and the other DCA orders go out, and it is tried again by itself
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), unit=U, start=10000.0)
step(bot, feed)
lv2 = lad_of(bot)["levels"][1]
st = refusing(ex, "dca", lv2)
step(bot, feed)
oo = orders(ex)
msg = " ".join(m for k, m in alerts if "did not take" in m)
check("DCA order 2 refused: the TP order and the other three DCA orders are placed", len([o for o in oo if o["side"] == "sell"]) == 1 and len([o for o in oo if o["side"] == "buy"]) == 3
      and lad_of(bot)["dca_missing"] == [2] and not lad_of(bot)["tp_missing"])
check("the alert names it with its price", f"DCA order 2 at {lv2:,.6g}" in msg and "-1140" in msg and "closes this trade at market" not in msg, msg[:300])
ids = sorted(o["id"] for o in oo)
st["on"] = False
step(bot, feed, minutes=1); step(bot, feed, minutes=1.2)
oo = orders(ex)
check("placed at the next try, the rest untouched", len([o for o in oo if o["side"] == "buy"]) == 4 and all(i in [o["id"] for o in oo] for i in ids)
      and not lad_of(bot).get("dca_missing"), str(len(oo)))

# ---- 6. a Manual + DCA position goes through the same handling; read-only mode is not swallowed
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=U, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
st = refusing(ex)
cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=bot.status["positions"][0]["plan"]["tp"])
step(bot, feed)
check("Manual + DCA with the TP order refused: its DCA orders are placed and the alert names the order",
      len([o for o in orders(ex) if o["side"] == "buy"]) == 4 and any("Manual + DCA" in m and "did not take the TP order" in m for k, m in alerts))
e = pos(ex).entry
tp = bot.st["strat"][list(bot.st["mlad"].values())[0]["id"]]["lad"]["tp"]
step(bot, feed, tp * 1.001)
check("... and it is closed at market when the price reaches its TP", pos(ex) is None and orders(ex) == [] and bot.st["trades"][-1]["rule"] == "Manual + DCA")

# ---- WEEX holding a pair as separated positions: said once, with what to change
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), start=10000.0)
ex.separated = {BTC}
step(bot, feed); step(bot, feed); step(bot, feed, minutes=5)
m = [t for k, t in alerts if "separated positions" in t]
check("separated mode on a pair: one alert naming the pair and the setting to change", len(m) == 1 and "BTCUSDT" in m[0] and "combined mode" in m[0], str(m))
ex.separated = set()
step(bot, feed, minutes=60 * 7)
check("not repeated once it is fixed", len([t for k, t in alerts if "separated positions" in t]) == 1)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
