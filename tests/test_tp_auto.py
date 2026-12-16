"""A TP that follows the day's volatility: the strategy's slow-day TP when the pair is moving half its usual or less, its full
TP at one and a half times its usual or more, and a straight line in between. Run:  python tests/test_tp_auto.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # the same practice harness: make, step, cmd, pos, check, LADDER
from tb import core                                                             # noqa: E402

AUTO = {**LADDER, "tp_auto": True, "vol_target_min": 1.0}                         # full TP 4 units; with 1 unit = 0.5% that is 2%, and 0.5% on a slow day
U = 0.005


def orders(ex, sym=BTC):
    return ex.open_orders([sym])


def row(bot, i=0):
    return bot.status["strategies"][i]


def lad_of(bot):
    for v in bot.st["strat"].values():
        if v.get("lad"):
            return v["lad"]
    return None


def tp_order(ex, side="sell"):
    hit = [o for o in orders(ex) if o["side"] == side and abs(o["usdt"]) > 0]
    far = max(hit, key=lambda o: o["price"]) if side == "sell" else min(hit, key=lambda o: o["price"])
    return far["price"]


def started(ratio, rule=None, votes=(5, 0), open_it=True, **kw):
    bot, ex, feed, alerts, sig = make([rule or AUTO], votes=votes if open_it else (0, 0), unit=U, start=10000.0, **kw)
    day = {"ratio": ratio}
    bot._vol_day = lambda sym, now: None if day["ratio"] is None else {"ratio": day["ratio"], "days": 11.5}
    step(bot, feed); step(bot, feed)
    return bot, ex, feed, alerts, sig, day


# ---- 1. off, as every strategy starts: the TP is the strategy's own number whatever the day is like
bot, ex, feed, alerts, sig, day = started(0.3, rule=LADDER)
check("off by default: a slow day changes nothing, the TP is 4 units", core.STRATEGY["tp_auto"] is False and abs(lad_of(bot)["tpf"] - 4 * U) < 1e-12
      and abs(tp_order(ex) / (pos(ex).entry * (1 + 4 * U)) - 1) < 3e-4 and row(bot)["tpu"] is None)

# ---- 2. on: the units for a new trade
for ratio, want, what in ((0.4, 1.0, "a slow day (0.4x usual): 1 unit"), (0.5, 1.0, "exactly half its usual: still 1 unit"), (1.6, 4.0, "a volatile day (1.6x): the full 4 units"),
                          (1.5, 4.0, "exactly one and a half times: 4 units"), (1.0, 2.5, "a usual day (1.0x): halfway, 2.5 units"), (0.75, 1.75, "0.75x: a quarter of the way, 1.75 units"),
                          (0.8, 2.0, "0.8x: 1.9, taken to the nearest quarter, 2 units"), (None, 4.0, "no volatility reading: the full TP, as before")):
    bot, ex, feed, alerts, sig, day = started(ratio)
    lad, p = lad_of(bot), pos(ex)
    check(what, abs(lad["tpf"] - want * U) < 1e-12 and lad["tpu"] == want and abs(tp_order(ex) / (p.entry * (1 + want * U)) - 1) < 3e-4 and len(orders(ex)) == 5,
          f"tpf {lad['tpf']:.5f}, order {tp_order(ex):.1f}, entry {p.entry:.1f}")
bot, ex, feed, alerts, sig, day = started(0.4)
check("the DCA step is not touched: still 4 units", abs(lad_of(bot)["stepf"] - 4 * U) < 1e-12)
check("the card's row says how many units and why", row(bot)["tpu"] == {"units": 1.0, "ratio": 0.4, "days": 11.5})
bot, ex, feed, alerts, sig, day = started(0.4, votes=(0, 5))
check("a short on a slow day: TP 1 unit below the entry price", pos(ex).side == "short" and abs(tp_order(ex, "buy") / (pos(ex).entry * (1 - U)) - 1) < 3e-4)
bot, ex, feed, alerts, sig, day = started(0.4, open_it=False)
check("while waiting, the card's next-trade TP is already the slow-day one", row(bot)["plan"] is not None and abs(row(bot)["plan"]["tpf"] - U) < 1e-12 and row(bot)["tpu"]["units"] == 1.0)

# ---- 3. an open trade follows too, in steps of half a unit or more
bot, ex, feed, alerts, sig, day = started(1.6)
e = pos(ex).entry
check("(opened on a volatile day at 4 units)", abs(tp_order(ex) / (e * 1.02) - 1) < 3e-4)
day["ratio"] = 1.0
step(bot, feed)
check("the day turns usual: the TP order moves to 2.5 units, the DCA orders stay", abs(tp_order(ex) / (e * 1.0125) - 1) < 3e-4 and len(orders(ex)) == 5 and lad_of(bot)["tpu"] == 2.5,
      f"{tp_order(ex):.1f}")
check("the log says so", any("TP goes from" in x["msg"] and "1.00x its usual" in x["msg"] for x in bot.st["events"]), str([x["msg"] for x in bot.st["events"][-2:]])[:300])
ids = sorted(o["id"] for o in orders(ex))
day["ratio"] = 0.9                                                               # 2.25 units: a quarter away from the 2.5 it has
step(bot, feed); step(bot, feed)
check("a change of less than half a unit leaves the orders alone", sorted(o["id"] for o in orders(ex)) == ids and lad_of(bot)["tpu"] == 2.5)
cmd(bot, "pause")
day["ratio"] = 0.4
step(bot, feed); step(bot, feed)
check("strategies paused: the TP is not moved", sorted(o["id"] for o in orders(ex)) == ids and lad_of(bot)["tpu"] == 2.5)
cmd(bot, "resume")
step(bot, feed)
check("resumed on a slow day: the TP moves to 1 unit", abs(tp_order(ex) / (e * 1.005) - 1) < 3e-4 and lad_of(bot)["tpu"] == 1.0)
day["ratio"] = 1.6
step(bot, feed)
check("volatile again: back out to the full 4 units", abs(tp_order(ex) / (e * 1.02) - 1) < 3e-4 and lad_of(bot)["tpu"] == 4.0)
lv = lad_of(bot)["levels"]
step(bot, feed, lv[0] * 0.999); step(bot, feed)                                   # DCA order 1 fills
p1 = pos(ex)
day["ratio"] = 0.4
step(bot, feed)
check("after a DCA fill the slow-day TP is 1 unit from the new avg. entry price", lad_of(bot)["rungs"] == 2 and abs(tp_order(ex) / (p1.entry * 1.005) - 1) < 3e-4, f"{tp_order(ex):.1f} vs {p1.entry * 1.005:.1f}")

# a TP that moves in behind the price closes the trade in profit
bot, ex, feed, alerts, sig, day = started(1.6)
e = pos(ex).entry
step(bot, feed, e * 1.008)                                                        # 0.8% up: short of the 2% TP
check("(0.8% in profit, TP at 2%: still open)", pos(ex) is not None)
day["ratio"] = 0.4                                                               # slow day: the TP is now 0.5%, which the price has passed
step(bot, feed); step(bot, feed)
t = bot.st["trades"][-1]
check("the day turns slow with the price already past the new TP: closed at once, in profit, filed as TP",
      pos(ex) is None and orders(ex) == [] and t["how"] == "target" and t["usdt"] > 0, str(t)[:200])

# ---- 4. the settings
bot, ex, feed, alerts, sig, day = started(1.0, rule=LADDER)
sid, e = bot.S["strategies"][0]["id"], pos(ex).entry
r = cmd(bot, "strategy_set", id=sid, fields={"tp_auto": True, "vol_target_min": 1.0})
step(bot, feed)
check("switching it on keeps the open trade with the strategy and moves its TP at the next check",
      r["ok"] and "TP follows the day's volatility: On" in r["msg"] and bot.status["positions"][0]["owner"] == "Signal ladder BTC"
      and abs(tp_order(ex) / (e * 1.0125) - 1) < 3e-4, r["msg"])
r = cmd(bot, "strategy_set", id=sid, fields={"vol_target_min": 2.0})
step(bot, feed)
check("a slow-day TP of 2 units: a usual day is now 3 units (the open trade moves by the half unit)", r["ok"] and "TP on a slow day: 2" in r["msg"]
      and abs(tp_order(ex) / (e * 1.015) - 1) < 3e-4, f"{r['msg']} / {tp_order(ex):.1f}")
r = cmd(bot, "strategy_set", id=sid, fields={"tp_auto": False})
step(bot, feed); step(bot, feed)
check("switched off: the open trade keeps the TP it has; nothing is redone", r["ok"] and abs(tp_order(ex) / (e * 1.015) - 1) < 3e-4 and row(bot)["tpu"] is None)
r = cmd(bot, "strategy_set", id=sid, fields={"tp_auto": True, "vol_target_min": 5.0})
check("a slow-day TP above the TP itself is refused", not r["ok"] and "not above the TP itself" in r["msg"], r["msg"])
r = cmd(bot, "strategy_set", id=sid, fields={"tp_auto": True, "vol_target_min": 0.1})
check("a slow-day TP under a quarter unit is refused", not r["ok"] and "0.25 units or more" in r["msg"], r["msg"])
r = cmd(bot, "strategy_set", id=sid, fields={"tp_auto": False, "vol_target_min": 5.0})
check("with it off the slow-day number is not checked", r["ok"], r["msg"])
m = core.meta()
f = m["kinds"]["signal_ladder"]["fields"]
check("both settings sit right under the TP on the signal ladder's form", f[f.index("vol_target") + 1:f.index("vol_target") + 3] == ["tp_auto", "vol_target_min"]
      and m["fields"]["tp_auto"]["type"] == "bool" and "slow day" in m["fields"]["tp_auto"]["hint"])

# ---- 5. signals only, and DCA + TP on a manual position
bot, ex, feed, alerts, sig, day = started(0.4, rule={**AUTO, "trade": False})
check("signals only: the trade on the books has the slow-day TP", lad_of(bot) is not None and not lad_of(bot)["live"] and abs(lad_of(bot)["tpf"] - U) < 1e-12)
day["ratio"] = 1.6
step(bot, feed)
check("... and follows the day as well", lad_of(bot)["tpu"] == 4.0 and abs(lad_of(bot)["tpf"] - 4 * U) < 1e-12)
bot, ex, feed, alerts, sig, day = started(0.4, open_it=False)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
plan = bot.status["positions"][0]["plan"]
check("DCA + TP for a manual position offers the TP the strategy would use today (1 unit)", plan is not None and abs(plan["tpf"] - U) < 1e-12 and abs(plan["stepf"] - 4 * U) < 1e-12)
cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"])
step(bot, feed)
ids = sorted(o["id"] for o in orders(ex))
day["ratio"] = 1.6
step(bot, feed); step(bot, feed)
check("once placed, a Manual + DCA position's TP is left where you agreed to it", sorted(o["id"] for o in orders(ex)) == ids and bot.status["positions"][0]["owner"] == "Manual + DCA")

# ---- 6. the measure itself: the last 24 hours against the days before
bot, ex, feed, alerts, sig = make([AUTO], votes=(0, 0), unit=U, start=10000.0)


def hourly(n, slow_last=24, big=0.01, small=0.005, end=None):
    end = feed.now() if end is None else end
    px, rows = 100.0, []
    for i in range(n):
        size = small if i >= n - slow_last else big
        px *= (1 + size) if i % 2 else (1 - size)
        rows.append((int((end - (n - i) * 3600) * 1000), px, 1.0))
    return rows


calls = {"n": 0}


def candles(rows):
    def f(sym, tf, limit=300):
        calls["n"] += 1
        check_tf.append((tf, limit))
        return rows[-limit:]
    return f


check_tf = []
bot.ex.closed_candles = candles(hourly(300))
v = core.Bot._vol_day(bot, BTC, feed.now())
check("hourly moves of 0.5% over the last 24 hours against 1% before: 0.5x the usual, over 11.5 days of history",
      v is not None and abs(v["ratio"] - 0.5) < 0.01 and v["days"] == 11.5 and check_tf[-1] == ("1h", 300), str(v))
core.Bot._vol_day(bot, BTC, feed.now() + 60)
check("the reading is kept for a few minutes, not fetched at every check", calls["n"] == 1)
check("which gives the slow-day TP", core.Bot._tp_units(bot, bot.S["strategies"][0], BTC, feed.now() + 60)[0] == 1.0)
bot._vd.clear()
bot.ex.closed_candles = candles(hourly(300, big=0.005, small=0.01))
v = core.Bot._vol_day(bot, BTC, feed.now())
check("the reverse (1% now, 0.5% before): 2x the usual, a volatile day", abs(v["ratio"] - 2.0) < 0.03 and core.Bot._tp_units(bot, bot.S["strategies"][0], BTC, feed.now())[0] == 4.0, str(v))
bot._vd.clear()
bot.ex.closed_candles = candles(hourly(60))
check("under three days of history: no reading", core.Bot._vol_day(bot, BTC, feed.now()) is None)
bot._vd.clear()
bot.ex.closed_candles = candles(hourly(300, end=feed.now() - 6 * 3600))
check("candles that stop hours ago: no reading", core.Bot._vol_day(bot, BTC, feed.now()) is None)
bot._vd.clear()


def broken(sym, tf, limit=300):
    raise RuntimeError("exchange not answering")


bot.ex.closed_candles = broken
check("the exchange not answering: no reading, and the TP is the full one", core.Bot._vol_day(bot, BTC, feed.now()) is None
      and core.Bot._tp_units(bot, bot.S["strategies"][0], BTC, feed.now()) == (4.0, None))

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
