"""One buy per 15-minute candle (on by default): after the first entry or a DCA fill, the next DCA order waits for the next
15-minute candle, and buys at the price then if the price has already gone past it. Run:  python tests/test_dca_candle.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # make, step, cmd, pos, check, LADDER, BTC
from tb import core  # noqa: E402

ON = {**LADDER, "dca_one": True, "dca_candle": True}


def lad_of(bot):
    return next((v["lad"] for v in bot.st["strat"].values() if v.get("lad")), None)


def buys(ex):
    return sorted(o["price"] for o in ex.open_orders([BTC]) if not o.get("reduce"))


def slot(feed):
    return int(feed.t // 900)


check("on by default for every signal ladder and range reversal, with a plain explanation",
      core.STRATEGY["dca_candle"] is True and "dca_candle" in core.KIND_INFO["signal_ladder"]["fields"] and "dca_candle" in core.KIND_INFO["range_reversal"]["fields"]
      and "15-minute candle" in core.FIELD_INFO["dca_candle"][2] and "dca_candle" in core.NO_RESET)

# ---- 1. the entry's candle: no DCA order yet
bot, ex, feed, alerts, sig = make([ON], votes=(6, 0), start=10000.0)
feed.t = 1_800_000_000 + 60                                           # 1 minute into a 15-minute candle
step(bot, feed, 60000.0)
s0 = slot(feed)
step(bot, feed)
lad = lad_of(bot)
check("a long opens; its TP goes out, its first DCA order waits for the next candle", pos(ex) and lad and buys(ex) == [] and lad.get("dca_wait") == (s0 + 1) * 900 + 1,
      str(ex.open_orders([BTC])))
step(bot, feed, lad["levels"][0] * 0.995)                               # through the DCA price in the same candle
step(bot, feed)
check("the price goes through the DCA price in the same candle: no second buy", lad_of(bot)["rungs"] == 1 and abs(pos(ex).entry - 60000) < 60 and buys(ex) == [])
low = lad_of(bot)["levels"][0] * 0.995
while slot(feed) == s0:
    step(bot, feed)
step(bot, feed)
step(bot, feed)
lad = lad_of(bot)
check("the next candle: the DCA order goes out at the price then (below its own price) and fills: the second buy, in its own candle",
      lad["rungs"] == 2 and abs(lad["levels"][0] - low) < 1e-6 and abs(lad["fills"][1]["price"] - low) < 1e-6, f"{lad['rungs']} {lad['levels'][:2]} {buys(ex)}")
s1 = lad["buy_slot"]
step(bot, feed, lad["levels"][1] * 0.99)                                # crash through DCA 2 in the same candle as DCA 1
step(bot, feed)
check("a crash through the next DCA price in that same candle: still no third buy", lad_of(bot)["rungs"] == 2 and buys(ex) == [] and slot(feed) == s1,
      f"{lad_of(bot)['rungs']} {buys(ex)} {slot(feed)} {s1}")
while slot(feed) == s1:
    step(bot, feed)
step(bot, feed)
step(bot, feed)
check("the candle after: the third buy", lad_of(bot)["rungs"] == 3)
fills = lad_of(bot)["fills"]
check("no two buys share a 15-minute candle", len({int(f["t"] // 900) for f in fills}) == len(fills), str([int(f['t'] // 900) for f in fills]))
check("the TP followed the new avg. entry price each time", abs(lad_of(bot)["tp"] / pos(ex).entry - 1 - lad_of(bot)["tpf"]) < 1e-9)

# ---- 2. a DCA order placed in its own candle rests at its own price when the price is above it
bot, ex, feed, alerts, sig = make([ON], votes=(6, 0), start=10000.0)
feed.t = 1_800_000_000 + 60
step(bot, feed, 60000.0)
s0 = slot(feed)
while slot(feed) == s0:
    step(bot, feed)
step(bot, feed)
lad = lad_of(bot)
check("price still above the DCA price in the next candle: the order rests at its own price, as before", buys(ex) == [round(lad["levels"][0], 8)] or buys(ex) == [lad["levels"][0]],
      f"{buys(ex)} {lad['levels'][0]}")

# ---- 3. off: DCA orders can fill back to back
bot, ex, feed, alerts, sig = make([{**ON, "dca_candle": False}], votes=(6, 0), start=10000.0)
feed.t = 1_800_000_000 + 60
step(bot, feed, 60000.0)
step(bot, feed)
lad = lad_of(bot)
check("off: the first DCA order rests right after the entry", len(buys(ex)) == 1)
for k in range(2):
    step(bot, feed, lad_of(bot)["levels"][k] * 0.999)
    step(bot, feed)
check("off: two DCA fills in the same candle as the entry", lad_of(bot)["rungs"] == 3 and slot(feed) == int((1_800_000_000 + 60) // 900), f"{lad_of(bot)['rungs']}")

# ---- 4. switching it is not a reset, and Manual + DCA takes it from the strategy
bot, ex, feed, alerts, sig = make([ON], votes=(0, 0), unit=0.005, start=10000.0)
sid = bot.S["strategies"][0]["id"]
r = cmd(bot, "strategy_set", id=sid, fields={"dca_candle": False})
check("switching it keeps the stats", r["ok"] and "start over" not in r["msg"], r["msg"])
cmd(bot, "strategy_set", id=sid, fields={"dca_candle": True})
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
step(bot, feed)
plan = [p for p in bot.status["positions"] if p["symbol"] == BTC][0]["plan"]
cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=plan["tp"])
check("Manual + DCA uses the strategy's one-buy-per-candle setting", bot.st["mlad"][BTC]["dca_candle"] is True)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
