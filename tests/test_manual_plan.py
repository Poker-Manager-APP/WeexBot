"""The same-side cooldown counted from any position that closes on the pair, and the DCA + TP plan a manual position can
take on with one tap. Run:  python tests/test_manual_plan.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # the same practice harness: make, step, cmd, pos, check, LADDER
from tb import core, dashboard                                                  # noqa: E402


def lad_of(bot, sid=None):
    for k, v in bot.st["strat"].items():
        if v.get("lad") and (sid is None or k == sid):
            return v["lad"]
    return None


def card(bot, sym=BTC):
    return [p for p in bot.status["positions"] if p["symbol"] == sym][0]


def orders(ex, sym=BTC):
    return ex.open_orders([sym])


# ---- 1. the cooldown after a released trade closes (what happened on the live account)
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 5), start=10000.0)          # 5 of 7 down: a short
step(bot, feed); step(bot, feed)
sid = bot.S["strategies"][0]["id"]
p = pos(ex)
check("the strategy opens a short and owns it", p is not None and p.side == "short" and card(bot)["owner"] == "Signal ladder BTC")
tp = lad_of(bot)["tp"]
r = cmd(bot, "strategy_set", id=sid, fields={"risk_pct": 0.15})
step(bot, feed)
check("changing the margin budget releases the trade: the position stays, as Manual, with its TP", r["ok"] and any("was released" in e["msg"] for e in bot.st["events"])
      and pos(ex) is not None and card(bot)["owner"] is None and lad_of(bot) is None, r["msg"])
t_close = feed.t
step(bot, feed, tp * 0.999)                                                       # the price reaches the TP: the Manual short closes
step(bot, feed)
check("the released short closes at its TP and is filed as Manual", pos(ex) is None and bot.st["trades"][-1]["rule"] == "Manual", str(bot.st["trades"][-1:]))
for _ in range(5):
    step(bot, feed)
row = bot.status["strategies"][0]
check("5 of 7 signals are still down, yet no new short opens: the cooldown counts from that close", pos(ex) is None and lad_of(bot) is None
      and row["wait"] is not None and row["wait"]["dir"] == -1, str(row.get("wait")))
check("the cooldown ends 60 minutes after the close", abs(row["wait"]["until"] - (bot.st["exits"][BTC]["t"] + 3600)) < 1 and bot.st["exits"][BTC]["t"] >= t_close)
r = cmd(bot, "strategy_set", id=sid, fields={"vol_target": 5.0})                 # an edit that resets the strategy's own state
for _ in range(3):
    step(bot, feed)
check("editing the strategy does not clear the cooldown", r["ok"] and pos(ex) is None and bot.status["strategies"][0]["wait"] is not None)
step(bot, feed, minutes=58)
check("after the 60 minutes the short opens again", pos(ex) is not None and pos(ex).side == "short")

# the other side is never held back
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="short", type="market", margin=100, leverage=10)
step(bot, feed)
cmd(bot, "close", symbol=BTC, side="short")
step(bot, feed)
sig["votes"] = (5, 0)
step(bot, feed); step(bot, feed)
check("a manual short closed by you: a long can open right away", pos(ex) is not None and pos(ex).side == "long")
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="short", type="market", margin=100, leverage=10)
step(bot, feed)
cmd(bot, "close", symbol=BTC, side="short")
step(bot, feed)
sig["votes"] = (0, 5)
for _ in range(4):
    step(bot, feed)
check("... and a short is held back for the 60 minutes", pos(ex) is None and bot.status["strategies"][0]["wait"]["dir"] == -1)
cmd(bot, "strategy_set", id=bot.S["strategies"][0]["id"], fields={"same_dir_wait": 0})
step(bot, feed); step(bot, feed)
check("with the cooldown set to 0 it opens at once", pos(ex) is not None and pos(ex).side == "short")
bot, ex, feed, alerts, sig = make([{**LADDER, "trade": False}], votes=(0, 5), start=10000.0)      # signals only
step(bot, feed); step(bot, feed)
tp = lad_of(bot)["tp"]
step(bot, feed, tp * 0.999); step(bot, feed)
check("a signals-only trade that closes leaves no cooldown for real positions on the pair", bot.st.get("exits", {}).get(BTC) is None)

# ---- 2. the plan shown for a manual position
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)      # 1 unit = 0.5%: TP 2%, DCA step 2%
step(bot, feed)
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
p, c = pos(ex), card(bot)
plan = c["plan"]
check("a manual position is published with a plan", c["owner"] is None and plan is not None and plan["from"] == "Signal ladder BTC")
check("TP: 4 units above the entry price", abs(plan["tp"] / p.entry - 1.02) < 1e-9 and abs(plan["tpf"] - 0.02) < 1e-12, str(plan["tp"]))
check("DCA orders: the strategy's number, each the size of the position, one step apart below the entry price",
      len(plan["dca"]) == 4 and all(abs(x["usdt"] - plan["value"]) < 1e-6 for x in plan["dca"])
      and all(abs(x["price"] / p.entry - (1 - 0.02 * (k + 1))) < 1e-9 for k, x in enumerate(plan["dca"])) and plan["why"] is None, str(plan["dca"]))
check("the totals if every DCA order fills: size, extra margin, avg. entry price, est. liq. price",
      abs(plan["total"] - 5 * plan["value"]) < 1e-6 and abs(plan["margin"] - 4 * plan["value"] / 10) < 1e-6 and plan["avg"] < p.entry
      and plan["liq"] < plan["dca"][-1]["price"], str(plan))
check("the position says since when it has been open, so the app asks about it once", c["since"] == bot.st["hand"][f"{BTC}|long"]["t0"])
before = [dict(o) for o in orders(ex)]
step(bot, feed)
check("showing the plan places nothing", orders(ex) == before and bot.st.get("mlad") == {})
check("the plan stays the same from one check to the next, so Yes places what was shown", card(bot)["plan"]["tp"] == plan["tp"] and card(bot)["plan"]["dca"] == plan["dca"])

# ---- 3. Yes: the orders go on, and are kept in step like a ladder's
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"])
check("Yes is accepted and says what will be placed", r["ok"] and "TP" in r["msg"] and "4 DCA orders" in r["msg"], r["msg"])
step(bot, feed)
oo = orders(ex)
tps = [o for o in oo if o["side"] == "sell"]
adds = sorted([o for o in oo if o["side"] == "buy"], key=lambda o: -o["price"])
check("on the exchange: one TP limit for the whole position and the four DCA limits at the prices shown",
      len(tps) == 1 and abs(tps[0]["price"] / plan["tp"] - 1) < 2e-4 and len(adds) == 4
      and all(abs(o["price"] / x["price"] - 1) < 2e-4 and abs(o["usdt"] / x["usdt"] - 1) < 0.02 for o, x in zip(adds, plan["dca"])), str(oo))
c = card(bot)
check("the position now reads Manual + DCA, managed like a ladder, with no plan button left", c["owner"] == "Manual + DCA" and c["managed"] == "ladder" and c["plan"] is None)
roles = [o["role"] for o in c["orders"]]
check("its orders are listed as TP and DCA orders; the TP cannot be cancelled, a DCA order can",
      roles.count("target") == 1 and roles.count("re-entry") == 4 and [o["can_cancel"] for o in c["orders"] if o["role"] == "target"] == [False]
      and all(o["can_cancel"] for o in c["orders"] if o["role"] == "re-entry"), str(roles))
check("it is not a card on the Strategies tab", [s["name"] for s in bot.status["strategies"]] == ["Signal ladder BTC"])
sig["votes"] = (5, 0)                                                             # the pair's own strategy now sees 5 of 7 up
step(bot, feed); step(bot, feed)
check("the pair's own strategy stands aside while it is open", abs(pos(ex).notional / p.notional - 1) < 0.01 and len(orders(ex)) == 5
      and not bot.st["strat"][bot.S["strategies"][0]["id"]].get("lad"))
sig["votes"] = (0, 0)
entry0 = p.entry
w_before = ex.snapshot().wallet
step(bot, feed, plan["dca"][0]["price"] * 0.999)                                  # the first DCA order fills
step(bot, feed)
p2, lad = pos(ex), lad_of(bot)
tp2 = [o for o in orders(ex) if o["side"] == "sell"]
check("a DCA fill: the position doubles and the TP moves to the new avg. entry price",
      abs(p2.notional / p.notional - 2) < 0.05 and len(tp2) == 1 and abs(tp2[0]["price"] / (p2.entry * 1.02) - 1) < 2e-4 and p2.entry < entry0
      and len([o for o in orders(ex) if o["side"] == "buy"]) == 3, f"{p2.notional} {tp2}")
check("an alert says the DCA order filled", any("Manual + DCA: DCA order 1/4 filled on BTCUSDT" in m for k, m in alerts), str(alerts[-2:]))
step(bot, feed, p2.entry * 1.0205)                                                 # the TP fills
step(bot, feed)
t = bot.st["trades"][-1]
check("the TP fills: the position is closed, the leftover DCA orders are cancelled, the plan is gone",
      pos(ex) is None and orders(ex) == [] and bot.st["mlad"] == {} and not [k for k in bot.st["strat"] if k.startswith("m")], str(orders(ex)))
check("it is filed in the history as Manual + DCA, with both orders and a profit", t["rule"] == "Manual + DCA" and t["how"] == "target" and t["entries"] == 2
      and len(t["fills"]) == 2 and t["fills"][0].get("hand") and t["usdt"] > 0 and t["live"], str(t))
gain = ex.snapshot().wallet - w_before - plan["value"] * 0.00055                  # the wallet's change since the entry, less the fee paid on the entry itself
check("the Realized PNL on file is what the wallet gained, entry fee included", abs(t["usdt"] - gain) < 0.02 * abs(gain) + 0.05, f"{t['usdt']:.3f} vs {gain:.3f}")
sig["votes"] = (5, 0)
for _ in range(3):
    step(bot, feed)
check("and the same-side cooldown of the pair's strategy counts from that close", pos(ex) is None and bot.status["strategies"][0]["wait"]["dir"] == 1)

# ---- 4. what Yes refuses
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="short", type="market", margin=100, leverage=10)
step(bot, feed)
plan = card(bot)["plan"]
check("a short: the TP is below the entry price and the DCA orders above it", plan["tp"] < pos(ex).entry < plan["dca"][0]["price"] < plan["dca"][-1]["price"])
r = cmd(bot, "hand_ladder", symbol=BTC, side="short", tp=plan["tp"] * 1.01)
check("a plan other than the one on the screen is refused, and nothing is placed", not r["ok"] and "changed" in r["msg"] and orders(ex) == [] and bot.st["mlad"] == {}, r["msg"])
step(bot, feed)
plan = card(bot)["plan"]
cmd(bot, "order", symbol=BTC, side="short", type="market", margin=50)             # the position grows after the plan was shown
r = cmd(bot, "hand_ladder", symbol=BTC, side="short", tp=plan["tp"], key=plan["key"])
check("a position that changed since the plan was shown is refused too", not r["ok"] and "changed" in r["msg"] and bot.st["mlad"] == {}, r["msg"])
step(bot, feed)
plan = card(bot)["plan"]
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"])
check("the wrong side is refused", not r["ok"] and "no open long" in r["msg"], r["msg"])
r = cmd(bot, "hand_ladder", symbol=BTC, side="short", tp=plan["tp"])
step(bot, feed)
check("the fresh plan is accepted", r["ok"] and card(bot)["owner"] == "Manual + DCA")
r = cmd(bot, "hand_ladder", symbol=BTC, side="short", tp=plan["tp"])
check("a second Yes on the same position is refused", not r["ok"] and "already manages" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="short", type="market", margin=50, tp=50000)
check("TP/SL with a further order is refused there, as on any ladder", not r["ok"] and "sets the TP itself" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="short", type="market", margin=50)
step(bot, feed); step(bot, feed)
tp1 = [o for o in orders(ex) if o["side"] == "buy"]
check("a further market order joins it, and the TP covers the larger position at the new avg. entry price",
      r["ok"] and len(tp1) == 1 and abs(tp1[0]["price"] / (pos(ex).entry * 0.98) - 1) < 3e-4, str(tp1))
r = cmd(bot, "close", symbol=BTC, side="short")
step(bot, feed)
t = bot.st["trades"][-1]
check("Close: the position and all its orders are gone, and it is filed as a manual close of Manual + DCA",
      r["ok"] and pos(ex) is None and orders(ex) == [] and bot.st["mlad"] == {} and t["rule"] == "Manual + DCA" and t["how"] == "closed by hand", str(t))

# ---- 5. fewer DCA orders when there is room for fewer, and where the plan comes from
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=400, leverage=10)        # 4,000 of the 20,000 the limits allow
step(bot, feed)
plan = card(bot)["plan"]
check("position limits: only the DCA orders that fit are offered, and the plan says why", len(plan["dca"]) == 4 or (len(plan["dca"]) < 4 and "position limits" in plan["why"]), str(plan["why"]))
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0, guard={"max_account_leverage": 1.0, "max_position_leverage": 1.0})
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=400, leverage=10)        # 4,000 of 10,000
step(bot, feed)
plan = card(bot)["plan"]
check("with limits of 1x equity a 4,000 USDT position gets one DCA order, not four", len(plan["dca"]) == 1 and "position limits" in plan["why"], str(plan))
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.02, start=10000.0)       # 1 unit = 2%: DCA step 8%
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
plan = card(bot)["plan"]
check("at 10x with 8% steps the liq. price comes first: fewer DCA orders, each still ahead of the liq. price at that point",
      len(plan["dca"]) < 4 and "liq. price" in plan["why"], str(plan["why"]) + " " + str(len(plan["dca"])))
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"])
step(bot, feed)
check("a plan with fewer orders places just those", r["ok"] and len([o for o in orders(ex) if o["side"] == "buy"]) == len(plan["dca"]))
bot, ex, feed, alerts, sig = make([], votes=(0, 0), unit=0.005, start=10000.0)            # no strategy at all
step(bot, feed)
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=100, leverage=5)
step(bot, feed)
plan = card(bot, ETH)["plan"]
check("with no signal ladder set up, the standard settings are used and named", plan is not None and plan["from"] == "the standard Signal ladder settings" and len(plan["dca"]) == 4)
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=100, leverage=5)
step(bot, feed)
check("on a pair without its own ladder, the plan comes from the ladder you have", card(bot, ETH)["plan"]["from"] == "Signal ladder BTC")
r = cmd(bot, "hand_ladder", symbol=ETH, side="long", tp=card(bot, ETH)["plan"]["tp"])
step(bot, feed)
check("and Yes works there", r["ok"] and card(bot, ETH)["owner"] == "Manual + DCA" and len(orders(ex, ETH)) == 5)

# a position already behind its entry price: the DCA orders start a step beyond the mark price; one past its TP gets no plan
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
e = pos(ex).entry
step(bot, feed, e * 0.97, minutes=16)                                             # 3% under the entry price, past where DCA order 1 would have been
plan = card(bot)["plan"]
check("3% behind: the plan is redone, and its DCA orders are spaced from the mark price, none where the price has already been",
      plan["anchor"] == "mark" and abs(plan["dca"][0]["price"] / (e * 0.97) - 0.98) < 1e-6 and abs(plan["tp"] / e - 1.02) < 1e-9, str(plan["dca"][:1]))
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"], key=plan["key"])
step(bot, feed)
buys = [o for o in orders(ex) if o["side"] == "buy"]
check("Yes there: every DCA order rests below the price, the position is not added to at once",
      r["ok"] and len(buys) == len(plan["dca"]) and all(o["price"] < feed.px[BTC] for o in buys) and abs(pos(ex).entry / e - 1) < 1e-9, r["msg"])
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
plan, e = card(bot)["plan"], pos(ex).entry
feed.px[BTC] = e * 1.03                                                           # the price runs past the TP before Yes is tapped
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"], key=plan["key"])
check("the price passed the TP since the plan was shown: Yes is refused, the position is not closed", not r["ok"] and "Nothing was placed" in r["msg"]
      and pos(ex) is not None and orders(ex) == [] and bot.st["mlad"] == {}, r["msg"])
step(bot, feed)
check("a position already past the TP it would get is offered no plan", card(bot)["plan"] is None and pos(ex) is not None)

# ---- 6. it survives a restart, a pause and the account's own close-all
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=100, leverage=5)
step(bot, feed)
cmd(bot, "hand_ladder", symbol=ETH, side="long", tp=card(bot, ETH)["plan"]["tp"])
step(bot, feed)
path = bot.path
bot.save()
bot2 = core.Bot(bot.cfg, ex, path, notify=lambda k, m: None, clock=feed.now)
bot2._fast = bot._fast
step(bot2, feed)
check("after a restart the position is still Manual + DCA with its orders", card(bot2, ETH)["owner"] == "Manual + DCA" and len(orders(ex, ETH)) == 5 and ETH in bot2.st["mlad"])
cmd(bot2, "pause")
step(bot2, feed)
check("paused: the orders stay on the exchange", len(orders(ex, ETH)) == 5)
cmd(bot2, "resume")
r = cmd(bot2, "close_all")
step(bot2, feed)
check("Close all closes it and removes its orders", r["ok"] and pos(ex, ETH) is None and orders(ex, ETH) == [] and bot2.st["mlad"] == {})
bot, ex, feed, alerts, sig = make([], mode="dry_run", start=10000.0)
r = cmd(bot, "hand_ladder", symbol=BTC, side="long")
check("read-only mode: refused", not r["ok"] and "read-only" in r["msg"], r["msg"])
check("the app may send the command", "hand_ladder" in dashboard.COMMANDS)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
