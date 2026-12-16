"""Range filter and max loss per trade on the signal ladder, the range reversal strategy, and the Open long / Open short
buttons on Advisor messages. Run:  python tests/test_range_tools.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # make, step, cmd, pos, check, LADDER, BTC
from tb import core  # noqa: E402


def with_range(bot, sig, lo, hi):
    """The test's fast signals, plus the 24 h low and high the range filter reads."""
    inner = bot._fast

    def fast(sym, now):
        r = inner(sym, now)
        r.update(lo=lo, hi=hi)
        return r
    bot._fast = fast


def card(bot):
    return bot.status["strategies"][0]


# ---- 1. range filter
check("the range filter and max loss have plain explanations", all(len(core.FIELD_INFO[k][2]) > 40 for k in ("range_filter", "max_loss_pct"))
      and "range_filter" in core.KIND_INFO["signal_ladder"]["fields"] and "max_loss_pct" in core.KIND_INFO["signal_ladder"]["fields"])
bot, ex, feed, alerts, sig = make([{**LADDER, "range_filter": 0.2}], votes=(6, 0))
with_range(bot, sig, 58000.0, 60200.0)
step(bot, feed, 60000.0)
step(bot, feed)
check("6/7 up but the price is in the top 20% of its 24 h range: no long", pos(ex) is None and (card(bot).get("rangef") or {}).get("dir") == 1, str(card(bot).get("rangef")))
step(bot, feed, 59000.0)
step(bot, feed)
check("lower in the range: the long opens", pos(ex) is not None and pos(ex).side == "long" and not card(bot).get("rangef"))
bot, ex, feed, alerts, sig = make([{**LADDER, "range_filter": 0.2, "long_only": False}], votes=(0, 6))
with_range(bot, sig, 59900.0, 62000.0)
step(bot, feed, 60000.0)
step(bot, feed)
check("a short at the bottom 20% of the range: held back too", pos(ex) is None and (card(bot).get("rangef") or {}).get("dir") == -1)
bot, ex, feed, alerts, sig = make([{**LADDER, "range_filter": 0.0}], votes=(6, 0))
with_range(bot, sig, 58000.0, 60200.0)
step(bot, feed, 60000.0)
check("off (0%): opens at the top as before", pos(ex) is not None)
r = cmd(bot, "strategy_set", id=bot.S["strategies"][0]["id"], fields={"range_filter": 0.6})
check("a range filter above 45% is refused", not r["ok"] and "range filter" in r["msg"], r["msg"])

# ---- 2. max loss per trade
bot, ex, feed, alerts, sig = make([{**LADDER, "max_loss_pct": 0.3}], votes=(6, 0))
step(bot, feed, 60000.0)
step(bot, feed)
lad = list(bot.st["strat"].values())[0]["lad"]
check("a long is open", pos(ex) is not None and lad and lad.get("live"))
budget, L = lad["budget"], lad["L"]
sig["votes"] = (0, 0)
px = 60000.0
while pos(ex) is not None and px > 40000:
    px *= 0.997
    step(bot, feed, px)
t = bot.st["trades"][-1] if bot.st.get("trades") else {}
check("the loss reached 30% of its margin budget: closed at market, filed as max loss per trade", pos(ex) is None and t.get("how") == "max loss"
      and -0.36 * budget <= t["usdt"] <= -0.29 * budget, f"{t.get('how')} {t.get('usdt')} {budget}")
check("no orders left behind", ex.open_orders([BTC]) == [])
check("the log says why in the bot's own words", any("max loss per trade" in m for k, m in alerts) or core.HOW_WORDS["max loss"] == "max loss per trade")

# ---- 3. range reversal
check("range reversal is offered with presets and tips", "range_reversal" in core.KIND_INFO and core.KIND_INFO["range_reversal"]["presets"]
      and all(len(core.FIELD_INFO[k][2]) > 40 for k in ("rr_zone", "rr_rsi")))
RR = {"name": "Range reversal BTC", "kind": "range_reversal", "trade": True, "refresh_seconds": 0, "symbol": BTC,
      **core.KIND_INFO["range_reversal"]["presets"][0]["fields"], "risk_pct": 0.1, "dca_one": False}
bot, ex, feed, alerts, sig = make([RR], votes=(0, 0))
rows = {"q": []}
feed.closed_candles = lambda sym, tf, limit=300: rows["q"][-limit:] if tf == "15m" else []


def candles(path):
    t0 = feed.t * 1000 - len(path) * 900_000
    rows["q"] = [(t0 + k * 900_000, x, 1.0) for k, x in enumerate(path)]


side = [60000 + 400 * ((k % 8) - 4) for k in range(280)]
candles(side + [59200 - 50 * k for k in range(19)] + [56300])
step(bot, feed, 56300.0)
step(bot, feed)
p = pos(ex)
check("price at the bottom of its 24 h range, RSI oversold, below the lower Bollinger Band: a long", p is not None and p.side == "long",
      str(card(bot).get("block") or card(bot).get("fastsig")))
check("the log says why", any("price at 0% of its 24 h range" in m and "below the lower Bollinger Band" in m for k, m in alerts), str([m for k, m in alerts][-2:])[:300])
bot, ex, feed, alerts, sig = make([RR], votes=(0, 0))
feed.closed_candles = lambda sym, tf, limit=300: rows["q"][-limit:] if tf == "15m" else []
candles(side + [60000] * 20)
step(bot, feed, 60000.0)
step(bot, feed)
check("mid-range, nothing stretched: no trade", pos(ex) is None)
bot, ex, feed, alerts, sig = make([{**RR, "long_only": False}], votes=(0, 0))
feed.closed_candles = lambda sym, tf, limit=300: rows["q"][-limit:] if tf == "15m" else []
candles(side + [60800 + 50 * k for k in range(19)] + [63850])
step(bot, feed, 63850.0)
step(bot, feed)
check("the mirror: top of the range, RSI overbought, above the upper band: a short", pos(ex) is not None and pos(ex).side == "short")

# ---- 4. Advisor messages carry Open long / Open short buttons
sent = []
bot, ex, feed, alerts, sig = make([LADDER], votes=(6, 0))
bot.notify = lambda k, m, actions=None: sent.append((k, m, actions))
cmd(bot, "advisor_on")
step(bot, feed, 60000.0)
hit = [x for x in sent if x[0] == "signal"]
check("an Advisor message has an Open long button for that pair, and one to open the app", hit and hit[-1][2] == [("Open long", f"order={BTC}&side=long"), ("Open the app", "")],
      str(hit[-1:])[:300])
check("and no order went out", pos(ex) is None and ex.open_orders([BTC]) == [])
bot, ex, feed, alerts, sig = make([LADDER], votes=(6, 0))
cmd(bot, "advisor_on")
step(bot, feed, 60000.0)
check("an old-style notifier without buttons still gets the message", any(k == "signal" for k, m in alerts))

# ---- 5. TP and DCA step as a fixed %
check("the fixed-% settings have plain explanations", all(len(core.FIELD_INFO[k][2]) > 40 for k in ("fixed_pct", "tp_pct", "dca_pct"))
      and core.STRATEGY["fixed_pct"] is False and core.STRATEGY["tp_pct"] == 0.0075 and core.STRATEGY["dca_pct"] == 0.01)
FX = {**LADDER, "fixed_pct": True, "tp_pct": 0.0075, "dca_pct": 0.01, "dca_one": True, "tp_auto": True}
bot, ex, feed, alerts, sig = make([FX], votes=(6, 0))
step(bot, feed, 60000.0)
step(bot, feed)
o = sorted(ex.open_orders([BTC]), key=lambda x: x["price"])
lad = list(bot.st["strat"].values())[0]["lad"]
check("TP 0.75% above the entry, the DCA order 1% below it, whatever the pair's units say", pos(ex) and len(o) == 2
      and abs(o[1]["price"] / pos(ex).entry - 1.0075) < 1e-6 and abs(o[0]["price"] / lad["p0"] - 0.99) < 1e-9 and lad["fixed"], str(o))
check("the next DCA orders are 2%, 3%, 4% from the first entry", [round(x / lad["p0"], 6) for x in lad["levels"]] == [0.99, 0.98, 0.97, 0.96], str(lad["levels"]))
step(bot, feed, 59350.0)
step(bot, feed)
p = pos(ex)
tp = [x for x in ex.open_orders([BTC]) if x.get("reduce")]
check("after the DCA fill the TP is 0.75% above the new avg. entry price", p and tp and abs(tp[0]["price"] / p.entry - 1.0075) < 1e-4, f"{tp} {p and p.entry}")
check("the TP that follows the day's volatility is ignored while the % is fixed", abs(lad["tpf"] - 0.0075) < 1e-12)
bot, ex, feed, alerts, sig = make([{**LADDER, "dca_one": True}], votes=(6, 0))
step(bot, feed, 60000.0)
step(bot, feed)
sid = bot.S["strategies"][0]["id"]
before = sorted((x["price"] for x in ex.open_orders([BTC])))
r = cmd(bot, "strategy_set", id=sid, fields={"fixed_pct": True, "tp_pct": 0.008, "dca_pct": 0.01})
step(bot, feed)
lad = list(bot.st["strat"].values())[0].get("lad")
check("switched on while a trade is open: that trade keeps its orders and its numbers, nothing is released, stats kept", r["ok"] and lad and not lad.get("fixed")
      and sorted(x["price"] for x in ex.open_orders([BTC])) == before and "start over" not in r["msg"] and "released" not in r["msg"], r["msg"])
check("the app says what changed", "Set TP and DCA as a fixed %: On" in r["msg"] and "TP %: 0.8%" in r["msg"], r["msg"])
r = cmd(bot, "strategy_set", id=sid, fields={"tp_pct": 0.5})
check("a TP % above 20% is refused", not r["ok"] and "0.1% to 20%" in r["msg"], r["msg"])
pl = bot._sl_plan({**bot.S["strategies"][0]}, 60000.0, 0.0015, 1000.0)
check("the next trade's plan uses the fixed %", abs(pl["tpf"] - 0.008) < 1e-12 and abs(pl["stepf"] - 0.01) < 1e-12)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
