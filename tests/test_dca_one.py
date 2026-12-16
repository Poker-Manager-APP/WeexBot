"""One DCA order at a time (the default): only the next DCA order rests on the exchange, and the one after it is placed
when that one fills. Run:  python tests/test_dca_one.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # the same practice harness: make, step, cmd, pos, check, LADDER
from tb import core                                                             # noqa: E402

U = 0.005                                                                         # 1 unit = 0.5%: TP 4 units = 2%, DCA step 2%
ONE = {k: v for k, v in LADDER.items() if k != "dca_one"}                         # the setting left out: what a strategy saved by an older version has
ALL = {**LADDER, "dca_one": False}


class BadRequest(Exception):
    pass


def buys(ex, sym=BTC):
    return sorted((o for o in ex.open_orders([sym]) if not o["reduce"]), key=lambda o: -o["price"])


def tps(ex, sym=BTC):
    return [o for o in ex.open_orders([sym]) if o["reduce"]]


def lad_of(bot):
    for v in bot.st["strat"].values():
        if v.get("lad"):
            return v["lad"]
    return None


def near(a, b):
    return abs(a / b - 1) < 1e-6


# ---- 1. the default: a trade opens with its TP order and one DCA order
bot, ex, feed, alerts, sig = make([ONE], votes=(5, 0), unit=U, start=10000.0)
check("new strategies and strategies saved by an older version get one DCA order at a time", core.STRATEGY["dca_one"] is True
      and "dca_one" not in ONE and bot.S["strategies"][0]["dca_one"] is True)
check("the setting is in the Signal ladder's form, with the DCA settings", "dca_one" in core.KIND_INFO["signal_ladder"]["fields"]
      and core.FIELD_INFO["dca_one"][0] == "One DCA order at a time" and core.FIELD_INFO["dca_one"][1] == "bool")
step(bot, feed); step(bot, feed)
p, lad = pos(ex), lad_of(bot)
L = list(lad["levels"])
check("a long opens: its TP order and only DCA order 1 are on the exchange", p is not None and len(tps(ex)) == 1 and len(buys(ex)) == 1 and near(buys(ex)[0]["price"], L[0])
      and near(tps(ex)[0]["price"], p.entry * 1.02), str(ex.open_orders([BTC])))
check("the plan still has all four DCA orders", len(L) == 4 and len(lad["sizes"]) == 5 and bot.status["strategies"][0]["lad"]["rungs"] == 1)
check("the log says how they are placed", any("4 DCA order(s), step 2.00%, placed one at a time" in m for k, m in alerts), str([m for k, m in alerts][-2:]))
ids = [o["id"] for o in ex.open_orders([BTC])]
step(bot, feed, minutes=0.5); step(bot, feed, minutes=0.5); step(bot, feed, minutes=0.5)
check("the following checks leave both orders alone", [o["id"] for o in ex.open_orders([BTC])] == ids)
rows = bot.status["positions"][0]["orders"]
check("the app lists the TP and the one DCA order under the position", [o["role"] for o in rows] == ["target", "re-entry"], str([o["role"] for o in rows]))
check("orders not yet placed still count toward the max size of all positions", abs(bot._resting() / sum(lad["sizes"][1:]) - 1) < 0.002
      and abs(bot.status["resting_usdt"] - bot._resting()) < 1e-6, f"{bot._resting()} vs {sum(lad['sizes'][1:])}")

# ---- 2. it fills: the TP moves and the next DCA order goes out
step(bot, feed, L[0] - 5)
step(bot, feed)
p2 = pos(ex)
check("DCA order 1 fills: the position grows and the bot counts it", p2.contracts > p.contracts and lad["rungs"] == 2 and any("DCA order 1/4 filled" in m for k, m in alerts))
check("the TP moves to the new avg. entry price", len(tps(ex)) == 1 and near(tps(ex)[0]["price"], p2.entry * 1.02) and tps(ex)[0]["price"] < p.entry * 1.02)
check("DCA order 2 is placed, and only that one", len(buys(ex)) == 1 and near(buys(ex)[0]["price"], L[1]), str(buys(ex)))

# ---- 3. the price falls through two levels between checks
step(bot, feed, L[2] - 5)                                                        # past DCA order 2 and DCA order 3
c3 = pos(ex).contracts
check("DCA order 2 fills and is counted; DCA order 3 is sent at its price although the price is already past it, so it fills at once", lad["rungs"] == 3
      and c3 > p2.contracts and all(near(o["price"], L[2]) for o in buys(ex)), str(buys(ex)))
step(bot, feed)
check("that fill is counted at the next check and DCA order 4 goes out", lad["rungs"] == 4 and pos(ex).contracts > p2.contracts * 1.9 and len(buys(ex)) == 1
      and near(buys(ex)[0]["price"], L[3]), str(buys(ex)))
step(bot, feed, L[3] - 5)
step(bot, feed)
p5 = pos(ex)
check("the last one fills: no DCA order left, the TP covers the whole position", lad["rungs"] == 5 and buys(ex) == [] and len(tps(ex)) == 1
      and near(tps(ex)[0]["price"], p5.entry * 1.02) and abs(tps(ex)[0]["qty"] - p5.contracts * 0.0001) < 1e-9, str(ex.open_orders([BTC])))
step(bot, feed, p5.entry * 1.021)
step(bot, feed)
t = bot.st["trades"][-1]
check("the trade closes at its TP and is filed with all five fills", pos(ex) is None and ex.open_orders([BTC]) == [] and t["how"] == "target" and len(t["fills"]) == 5, str(t)[:200])

# ---- 4. the setting is changed while a trade is open
bot, ex, feed, alerts, sig = make([ONE], votes=(5, 0), unit=U, start=10000.0)
step(bot, feed); step(bot, feed)
lad = lad_of(bot)
L, sid = list(lad["levels"]), bot.S["strategies"][0]["id"]
r = cmd(bot, "strategy_set", id=sid, fields={"dca_one": False})
check("switching it off keeps the open trade with the strategy, and the change is confirmed in words", r["ok"] and "One DCA order at a time: Off" in r["msg"]
      and "start over" not in r["msg"] and lad_of(bot) is lad, r["msg"])
step(bot, feed)
check("at the next check all four DCA orders rest on the exchange", [round(o["price"], 4) for o in buys(ex)] == [round(x, 4) for x in L] and len(tps(ex)) == 1, str(buys(ex)))
r = cmd(bot, "strategy_set", id=sid, fields={"dca_one": True})
step(bot, feed)
check("switched on again: the three further ones are cancelled, DCA order 1 and the TP stay", r["ok"] and "One DCA order at a time: On" in r["msg"] and len(buys(ex)) == 1
      and near(buys(ex)[0]["price"], L[0]) and len(tps(ex)) == 1 and pos(ex) is not None, str(buys(ex)))

# ---- 5. a trade opened by the version before this one, with every DCA order resting
bot, ex, feed, alerts, sig = make([ALL], votes=(5, 0), unit=U, start=10000.0)
step(bot, feed); step(bot, feed)
lad = lad_of(bot)
check("(set-up) four DCA orders rest, as the older version placed them", len(buys(ex)) == 4)
lad["order"] = lad["order"][:2]                                                  # the mark the older version kept
bot.S["strategies"][0].pop("dca_one")                                            # and its settings have no such field
bot.st["settings"] = core.validate_settings(bot.S) if hasattr(core, "validate_settings") else bot.S
step(bot, feed)
check("after the update the bot keeps DCA order 1 and the TP, and takes the other three off the exchange", len(buys(ex)) == 1 and near(buys(ex)[0]["price"], lad["levels"][0])
      and len(tps(ex)) == 1 and pos(ex) is not None and lad["rungs"] == 1, str(buys(ex)))

# ---- 6. your own limit order on the pair is always on the exchange
bot, ex, feed, alerts, sig = make([ONE], votes=(5, 0), unit=U, start=10000.0)
step(bot, feed); step(bot, feed)
lad = lad_of(bot)
L = list(lad["levels"])
mid = (L[1] + L[2]) / 2
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", margin=30, leverage=10, price=mid)
step(bot, feed)
check("a limit order you place on the pair rests on the exchange next to DCA order 1", r["ok"] and len(buys(ex)) == 2 and near(buys(ex)[0]["price"], L[0])
      and near(buys(ex)[1]["price"], mid), str(buys(ex)))
step(bot, feed, L[0] - 5)
step(bot, feed)
check("DCA order 1 fills: DCA order 2 goes out, your order still rests", lad["rungs"] == 2 and sorted(round(o["price"], 4) for o in buys(ex)) == sorted([round(L[1], 4), round(mid, 4)]),
      str(buys(ex)))

# ---- 7. cancelling the one DCA order that is out
bot, ex, feed, alerts, sig = make([ONE], votes=(5, 0), unit=U, start=10000.0)
step(bot, feed); step(bot, feed)
lad = lad_of(bot)
L = list(lad["levels"])
step(bot, feed)
row = [o for o in bot.status["positions"][0]["orders"] if o["role"] == "re-entry"]
r = cmd(bot, "order_cancel", symbol=BTC, id=row[0]["id"])
check("it can be cancelled and leaves the plan", r["ok"] and len(lad["levels"]) == 3 and near(lad["levels"][0], L[1]), r["msg"])
step(bot, feed)
check("the one after it is then placed, alone", len(buys(ex)) == 1 and near(buys(ex)[0]["price"], L[1]) and len(tps(ex)) == 1, str(buys(ex)))

# ---- 8. the exchange will not take the next DCA order (for one: the balance is in use elsewhere)
bot, ex, feed, alerts, sig = make([ONE], votes=(5, 0), unit=U, start=10000.0)
state, real = {"on": True, "n": 0}, ex.place_limit


def limit(sym, side, usdt, price):
    state["n"] += 1
    if state["on"]:
        raise BadRequest("weex insufficient available balance")
    return real(sym, side, usdt, price)


ex.place_limit = limit
step(bot, feed); step(bot, feed)
lad = lad_of(bot)
msg = " ".join(m for k, m in alerts if "did not take" in m)
check("DCA order 1 refused: the TP order is placed, the alert names the order, and the later ones are not sent", len(tps(ex)) == 1 and buys(ex) == [] and state["n"] == 1
      and lad["dca_missing"] == [1] and f"DCA order 1 at {lad['levels'][0]:,.6g}" in msg and "insufficient available balance" in msg, msg[:300])
step(bot, feed, minutes=0.5); step(bot, feed, minutes=0.5)
check("it is not resent at every check", state["n"] == 1)
state["on"] = False
step(bot, feed, minutes=1.5)
check("tried again after 2 minutes: DCA order 1 is on the exchange, alone", state["n"] == 2 and len(buys(ex)) == 1 and near(buys(ex)[0]["price"], lad["levels"][0])
      and not lad.get("dca_missing"), str(buys(ex)))

# ---- 9. the next DCA order is under the market's min. order size: the one after it takes its place
bot, ex, feed, alerts, sig = make([ONE], votes=(5, 0), unit=U, start=10000.0)
real, first = ex.place_limit, {}


def small(sym, side, usdt, price):
    first.setdefault("p", price)
    if price == first["p"]:
        raise ValueError(f"below the min. order size for BTCUSDT: {usdt:.2f} USDT")
    return real(sym, side, usdt, price)


ex.place_limit = small
step(bot, feed); step(bot, feed)
lad = lad_of(bot)
check("DCA order 1 cannot be placed on this market: DCA order 2 is on the exchange instead, and the card says so", len(buys(ex)) == 1 and near(buys(ex)[0]["price"], lad["levels"][1])
      and "DCA order 1" in (bot.status["strategies"][0].get("block") or ""), str(bot.status["strategies"][0].get("block")))

# ---- 10. paused, and switched off
bot, ex, feed, alerts, sig = make([ONE], votes=(5, 0), unit=U, start=10000.0)
step(bot, feed); step(bot, feed)
lad = lad_of(bot)
L = list(lad["levels"])
cmd(bot, "pause")
step(bot, feed, L[0] - 5)
step(bot, feed)
check("paused: a running trade still gets its next DCA order after a fill", lad["rungs"] == 2 and len(buys(ex)) == 1 and near(buys(ex)[0]["price"], L[1]), str(buys(ex)))
cmd(bot, "resume")
r = cmd(bot, "bot_off")
step(bot, feed, L[1] - 5)
step(bot, feed)
check("the bot switched off: the DCA order on the exchange fills there, and no further one is placed", r["ok"] and pos(ex).contracts > 0 and buys(ex) == [], str(buys(ex)))
cmd(bot, "bot_on")
step(bot, feed)
check("switched on again: the fill is counted and DCA order 3 goes out", lad["rungs"] == 3 and len(buys(ex)) == 1 and near(buys(ex)[0]["price"], L[2]), str(buys(ex)))

# ---- 11. a short mirrors it
bot, ex, feed, alerts, sig = make([ONE], votes=(0, 5), unit=U, start=10000.0)
step(bot, feed); step(bot, feed)
lad, p = lad_of(bot), pos(ex)
sells = [o for o in ex.open_orders([BTC]) if not o["reduce"]]
check("a short: its TP below and only DCA order 1 above the price", p.side == "short" and len(sells) == 1 and near(sells[0]["price"], lad["levels"][0]) and lad["levels"][0] > p.entry
      and len(tps(ex)) == 1 and tps(ex)[0]["price"] < p.entry, str(ex.open_orders([BTC])))

# ---- 12. DCA + TP on a manual position follows the setting of the strategy its plan comes from
bot, ex, feed, alerts, sig = make([ONE], votes=(0, 0), unit=U, start=10000.0)
ex.prepare_symbol(BTC, 10)
ex.place_order(BTC, "long", 1000.0)
step(bot, feed); step(bot, feed)
row = bot.status["positions"][0]
plan = row["plan"]
check("the plan for a manual position says its DCA orders are placed one at a time", plan and plan["one"] is True and len(plan["dca"]) == 4, str(plan)[:200])
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"], key=plan["key"])
check("Yes: the answer says so", r["ok"] and "4 DCA orders, one at a time" in r["msg"] and "The TP and the first DCA order" in r["msg"], r["msg"])
step(bot, feed)
check("the TP order and only DCA order 1 are placed", len(tps(ex)) == 1 and len(buys(ex)) == 1 and near(buys(ex)[0]["price"], plan["dca"][0]["price"]), str(buys(ex)))
step(bot, feed, plan["dca"][0]["price"] - 5)
step(bot, feed)
check("it fills: the TP moves and DCA order 2 goes out", len(buys(ex)) == 1 and near(buys(ex)[0]["price"], plan["dca"][1]["price"]) and near(tps(ex)[0]["price"], pos(ex).entry * 1.02),
      str(buys(ex)))
bot, ex, feed, alerts, sig = make([ALL], votes=(0, 0), unit=U, start=10000.0)
ex.prepare_symbol(BTC, 10)
ex.place_order(BTC, "long", 1000.0)
step(bot, feed); step(bot, feed)
plan = bot.status["positions"][0]["plan"]
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"], key=plan["key"])
step(bot, feed)
check("with the setting off in that strategy, all four are placed at once, as before", plan["one"] is False and r["ok"] and "one at a time" not in r["msg"] and len(buys(ex)) == 4, r["msg"])

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
