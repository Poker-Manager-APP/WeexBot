"""The bot cancels only the orders it placed itself: a close order you put on a position the bot manages (a signal ladder,
or Manual + DCA) stays when the bot moves its TP and DCA orders, and a position the exchange leaves out of one answer does
not end the trade. Run:  python tests/test_own_orders.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # make, step, cmd, pos, check, LADDER, BTC
from tb import core  # noqa: E402


def lad_of(bot):
    for v in bot.st["strat"].values():
        if v.get("lad"):
            return v["lad"]
    return None


def mine(ex, price):
    return [o for o in ex.open_orders([BTC]) if o["price"] and abs(o["price"] - price) < 1e-6]


def roles(bot):
    return {round(o["price"] or 0): (o["role"], o["can_cancel"]) for p in bot.status["positions"] if p["symbol"] == BTC for o in p["orders"]}


# ---- 1. a signal ladder: your limit close stays through a DCA fill
bot, ex, feed, alerts, sig = make([{**LADDER, "dca_one": True}], votes=(6, 0), start=10000.0)
step(bot, feed, 60000.0)
step(bot, feed)
lad = lad_of(bot)
tp0 = lad["tp"]
check("the ladder knows its own orders by id", lad.get("tp_id") and len(lad.get("ids", [])) == 2, str(lad.get("ids")))
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", reduce=True, size=20, price=61500)
check("a limit close of your own is accepted on a position the bot manages", r["ok"] and "limit order placed" in r["msg"], r["msg"])
step(bot, feed)
check("it rests next to the bot's TP", mine(ex, 61500) and mine(ex, tp0))
rl = roles(bot)
check("the app shows the bot's TP (cannot be cancelled) and your close order (can be)", rl.get(round(tp0)) == ("target", False) and rl.get(61500) == ("close", True), str(rl))
step(bot, feed, lad["levels"][0] * 0.999)
step(bot, feed)
lad = lad_of(bot)
check("a DCA order fills: the bot moves its TP and places the next DCA order", lad["rungs"] == 2 and abs(lad["tp"] - tp0) > 1 and mine(ex, lad["tp"]) and mine(ex, lad["levels"][1]))
check("and your close order is still there", len(mine(ex, 61500)) == 1, str(ex.open_orders([BTC])))
check("the old TP is gone: one TP, not two", not mine(ex, tp0))
r = cmd(bot, "order_cancel", symbol=BTC, id=mine(ex, lad["tp"])[0]["id"])
check("the bot's own TP still cannot be cancelled from the app", not r["ok"] and "own TP order" in r["msg"], r["msg"])
r = cmd(bot, "order_cancel", symbol=BTC, id=mine(ex, 61500)[0]["id"])
check("your close order can", r["ok"] and not mine(ex, 61500), r["msg"])

# ---- 2. a close order placed on the exchange itself, not through the app
bot, ex, feed, alerts, sig = make([{**LADDER, "dca_one": True}], votes=(6, 0), start=10000.0)
step(bot, feed, 60000.0)
step(bot, feed)
p = pos(ex)
ex.place_order(BTC, "long", 30.0, "limit", 61800.0, reduce=True, max_contracts=p.contracts // 3)
step(bot, feed)
lad = lad_of(bot)
step(bot, feed, lad["levels"][0] * 0.999)
step(bot, feed)
check("an order you placed on the exchange stays when the bot redoes its own", lad_of(bot)["rungs"] == 2 and len(mine(ex, 61800)) == 1)
step(bot, feed, lad_of(bot)["levels"][1] * 0.999)
step(bot, feed)
check("and after the next DCA fill too", lad_of(bot)["rungs"] == 3 and len(mine(ex, 61800)) == 1)

# ---- 3. Manual + DCA: your own adds change the size, your close order stays
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
plan = [p for p in bot.status["positions"] if p["symbol"] == BTC][0]["plan"]
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"])
step(bot, feed)
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", reduce=True, size=40, price=62500)
step(bot, feed)
check("Manual + DCA: your close order rests with the bot's TP and DCA order", r["ok"] and mine(ex, 62500) and lad_of(bot).get("tp_id"), r["msg"])
for _ in range(3):                                                    # three adds of your own at market: the size changes each time
    cmd(bot, "order", symbol=BTC, side="long", type="market", margin=50, leverage=10)
    step(bot, feed, minutes=1)
    step(bot, feed)
lad = lad_of(bot)
check("after each of your adds the bot redoes its TP and DCA orders, and leaves yours", len(mine(ex, 62500)) == 1 and mine(ex, lad["tp"]) and len([o for o in ex.open_orders([BTC]) if o.get("reduce")]) == 2,
      str(ex.open_orders([BTC])))

# ---- 4. a trade from before ids were kept: its own orders are found by price
bot, ex, feed, alerts, sig = make([{**LADDER, "dca_one": False}], votes=(6, 0), start=10000.0)
step(bot, feed, 60000.0)
step(bot, feed)
lad = lad_of(bot)
lad.pop("ids"), lad.pop("tp_id")
p = pos(ex)
ex.place_order(BTC, "long", 30.0, "limit", 61900.0, reduce=True, max_contracts=p.contracts // 3)
step(bot, feed, lad["levels"][0] * 0.999)
step(bot, feed)
lad = lad_of(bot)
check("an older trade: its TP and DCA orders found by price and redone, your close order kept", len(mine(ex, 61900)) == 1 and len(mine(ex, lad["tp"])) == 1
      and len([o for o in ex.open_orders([BTC]) if not o.get("reduce")]) == len(lad["levels"]) - 1 and lad.get("ids"), str(ex.open_orders([BTC])))

# ---- 5. the exchange leaves the position out of one answer
bot, ex, feed, alerts, sig = make([{**LADDER, "dca_one": True}], votes=(6, 0), start=10000.0)
step(bot, feed, 60000.0)
step(bot, feed)
before = sorted(o["price"] for o in ex.open_orders([BTC]))
real = ex.snapshot
blank = {"n": 1}


def flaky():
    s = real()
    if blank["n"] > 0:
        blank["n"] -= 1
        return type(s)(s.wallet, s.available, s.upnl, s.equity, [q for q in s.positions if q.symbol != BTC])
    return s


ex.snapshot = flaky
step(bot, feed)
ex.snapshot = real
check("missing from one answer, but there on a second look: the trade goes on, nothing cancelled", lad_of(bot) and sorted(o["price"] for o in ex.open_orders([BTC])) == before
      and not [t for t in bot.st.get("trades", []) if t.get("how") == "closed outside the bot"])
blank["n"] = 2
ex.snapshot = flaky
step(bot, feed)
ex.snapshot = real
check("missing from two answers in a row while its TP order still waits: not filed yet, nothing cancelled, said in the log", lad_of(bot) and lad_of(bot).get("gone")
      and sorted(o["price"] for o in ex.open_orders([BTC])) == before and any("looks again at the next check" in m for m in [e["msg"] for e in bot.st["events"]]))
step(bot, feed)
check("back at the next check: carries on as before", lad_of(bot) and not lad_of(bot).get("gone") and sorted(o["price"] for o in ex.open_orders([BTC])) == before)
tp = lad_of(bot)["tp"]
step(bot, feed, tp * 1.001)
step(bot, feed)
t = bot.st["trades"][-1] if bot.st.get("trades") else {}
check("a real close at the TP is still filed at once, and the DCA order removed", lad_of(bot) is None and t.get("how") == "target" and ex.open_orders([BTC]) == [], str(t)[:200])

# ---- 6. the exchange does not cancel: no second TP is placed
bot, ex, feed, alerts, sig = make([{**LADDER, "dca_one": True}], votes=(6, 0), start=10000.0)
step(bot, feed, 60000.0)
step(bot, feed)
lad = lad_of(bot)
real_cancel = ex.cancel_order
ex.cancel_order = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("timeout"))
step(bot, feed, lad["levels"][0] * 0.999)
step(bot, feed)
n_tp = len([o for o in ex.open_orders([BTC]) if o.get("reduce")])
check("its own orders could not be cancelled: nothing new placed, error said, tried again", n_tp == 1 and any("did not cancel" in e["msg"] for e in bot.st["events"]), str(ex.open_orders([BTC])))
ex.cancel_order = real_cancel
step(bot, feed)
lad = lad_of(bot)
check("once the exchange answers: TP and DCA orders redone, still one TP", len([o for o in ex.open_orders([BTC]) if o.get("reduce")]) == 1 and mine(ex, lad["tp"]) and lad["rungs"] == 2)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
