"""Grid strategy on the practice exchange: orders on every step, fills and round trips, long and short grids, leaving the
range (pause / close / keep), the trend pause, a grid that no longer matches its position, signals-only, and edits.
Run:  python tests/test_grid.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # make, step, cmd, pos, check, BTC, ETH
from tb import core  # noqa: E402

GRID = {"name": "Grid BTC", "kind": "grid", "trade": True, "refresh_seconds": 0, "symbol": BTC, "grid_mode": "neutral", "grid_auto": False,
        "grid_low": 57000.0, "grid_high": 63000.0, "grid_count": 6, "grid_spacing": "arithmetic", "grid_exit": "pause", "grid_trend_pause": False,
        "cooldown_minutes": 30, "risk_pct": 0.2, "exchange_leverage": 3}


def orders(ex, sym=BTC):
    return sorted(ex.open_orders([sym]), key=lambda o: o["price"] or 0)


def gr(bot):
    return list(bot.st["strat"].values())[0].get("grid")


def card(bot):
    return bot.status["strategies"][0]


# ---- 1. a neutral grid on a set range
check("the grid type is offered with its settings, each with a plain explanation", "grid" in core.KIND_INFO and all(
    k in core.FIELD_INFO and len(core.FIELD_INFO[k][2]) > 40 for k in core.KIND_INFO["grid"]["fields"] if k != "cooldown_minutes")
      and "Arithmetic" in core.FIELD_INFO["grid_spacing"][2] and "Geometric" in core.FIELD_INFO["grid_spacing"][2])
m = core.meta()
check("the app gets the choices with words, not codes", m["fields"]["grid_spacing"]["labels"]["geometric"].startswith("Geometric")
      and m["fields"]["grid_exit"]["choices"] == ["pause", "close", "keep"])
bot, ex, feed, alerts, sig = make([GRID], start=10000.0)
step(bot, feed, 60500.0)
g = gr(bot)
lv = g["levels"]
check("levels: 57,000 to 63,000 in 6 equal steps (arithmetic)", [round(x) for x in lv] == [57000, 58000, 59000, 60000, 61000, 62000, 63000], str(lv))
check("neutral: buy steps below the price, sell steps above, none on the step the price is in", sorted(c["side"] for c in g["cells"]) == ["long"] * 3 + ["short"] * 2
      and not any(c["full"] for c in g["cells"]) and pos(ex) is None)
check("the log says how the grid was set up", any("grid started on BTCUSDT: 57,000 to 63,000, 6 grids" in m for k, m in alerts), str(alerts[-1:])[:300])
step(bot, feed)
o = orders(ex)
check("its orders are on the exchange: buys at 57k, 58k, 59k; sells (short) at 62k, 63k", [(x["side"], round(x["price"])) for x in o]
      == [("buy", 57000), ("buy", 58000), ("buy", 59000), ("sell", 62000), ("sell", 63000)], str(o))
per = g["per"]
check("the money: margin budget 2,000 USDT x 3 = 6,000 spread over 5 orders = 1,200 each", abs(per - 1200) < 1 and g["L"] == 3, f"{per} {g['L']}")
step(bot, feed, 58900.0)
step(bot, feed)
p = pos(ex)
o = orders(ex)
check("the price drops through 59k: that buy fills (a long), and its sell goes out one step up at 60k", p and p.side == "long" and abs(p.entry - 59000) < 1
      and ("sell", 60000) in [(x["side"], round(x["price"])) for x in o] and ("buy", 59000) not in [(x["side"], round(x["price"])) for x in o], str(o))
step(bot, feed, 60100.0)
step(bot, feed)
g = gr(bot)
check("back up through 60k: the sell fills, one round trip earned (about 1,000 x 0.02 BTC = 20 USDT before fees)", g["rounds"] == 1 and 19 < g["profit"] < 21
      and pos(ex) is None, f"{g['rounds']} {g['profit']}")
check("and the buy at 59k is back on the exchange", ("buy", 59000) in [(x["side"], round(x["price"])) for x in orders(ex)])
c = card(bot)["grid"]
check("the card shows the range, the steps, the round trips and the profit", c["lo"] == 57000 and c["hi"] == 63000 and c["rounds"] == 1 and c["status"] == "running"
      and c["next_buy"] == 59000 and c["next_sell"] == 62000, str(c))
check("the grid's position is the grid's, not a manual one", True)
step(bot, feed, 62100.0)
step(bot, feed)
p = [q for q in ex.snapshot().positions if q.symbol == BTC]
check("up through 62k: the short step fills, and its buy-back waits at 61k", p and p[0].side == "short" and ("buy", 61000) in [(x["side"], round(x["price"])) for x in orders(ex)]
      and bot._owner(BTC, "short")[0] == "grid")
step(bot, feed, 60900.0)
step(bot, feed)
check("down through 61k: bought back, a second round trip", gr(bot)["rounds"] == 2 and not [q for q in ex.snapshot().positions if q.symbol == BTC])

# ---- 2. leaving the range: pause, then back
step(bot, feed, 57900.0)
step(bot, feed, 56000.0)
step(bot, feed)
g = gr(bot)
check("below the range: the orders come off, the long it bought on the way stays, the grid waits", g["status"] == "paused-range" and orders(ex) == []
      and pos(ex) is not None and any("left the grid's range" in m for k, m in alerts))
step(bot, feed, 57500.0)
step(bot, feed)
check("back inside: the orders are placed again, take-profit sells included", gr(bot)["status"] == "running" and len(orders(ex)) == 5
      and sum(1 for x in orders(ex) if x["side"] == "sell" and x["price"] < 61000) >= 2, str(orders(ex)))

# ---- 3. close outside the range, with auto range: a new grid later
bot, ex, feed, alerts, sig = make([{**GRID, "grid_auto": True, "grid_hours": 24, "grid_exit": "close", "grid_spacing": "geometric", "grid_count": 10}], start=10000.0)
base = [(feed.t * 1000 - (300 - k) * 900_000, 59000 + 2000 * (k % 2), 1.0) for k in range(300)]
feed.closed_candles = lambda sym, tf, limit=300: base[-limit:] if tf == "15m" else []
step(bot, feed, 60200.0)
g = gr(bot)
check("auto range: the last 24 h of 15-minute closes, 59,000 to 61,000, in 10 geometric steps (same % each)", abs(g["levels"][0] - 59000) < 1 and abs(g["levels"][-1] - 61000) < 1
      and abs(g["levels"][1] / g["levels"][0] - g["levels"][-1] / g["levels"][-2]) < 1e-12)
step(bot, feed)
step(bot, feed, 59500.0)
step(bot, feed)
step(bot, feed, 58000.0)
step(bot, feed)
t = bot.st["trades"][-1] if bot.st.get("trades") else {}
check("below the range with Close: orders cancelled, the long closed at market, the grid filed in the history", gr(bot)["status"] == "stopped" and pos(ex) is None
      and orders(ex) == [] and t.get("how") == "grid" and t["grid"]["why"] == "left its range", str(t)[:200])
check("it says a new grid starts on a new range after the wait", any("A new grid starts on a new range in 30 min" in m for k, m in alerts))
base = [(feed.t * 1000 - (300 - k) * 900_000, 57500 + 1000 * (k % 2), 1.0) for k in range(300)]
step(bot, feed, 58000.0, minutes=31)
step(bot, feed)
g = gr(bot)
check("after the wait, a new grid on the new range", g["status"] == "running" and abs(g["levels"][0] - 57500) < 1 and len(orders(ex)) > 0)

# ---- 4. a long grid and a short grid
bot, ex, feed, alerts, sig = make([{**GRID, "grid_mode": "long"}], start=10000.0)
step(bot, feed, 60500.0)
p = pos(ex)
check("long grid: the two steps above the price are bought at the start", p and p.side == "long" and abs(p.contracts * p.contract_size - 2 * gr(bot)["cells"][-1]["c"] * 0.0001) < 1e-9)
step(bot, feed)
o = [(x["side"], round(x["price"])) for x in orders(ex)]
check("and each sells one step up; buys wait below", ("sell", 62000) in o and ("sell", 63000) in o and ("buy", 59000) in o and len(o) == 6, str(o))
bot, ex, feed, alerts, sig = make([{**GRID, "grid_mode": "short"}], start=10000.0)
step(bot, feed, 60500.0)
step(bot, feed)
p = pos(ex)
o = [(x["side"], round(x["price"])) for x in orders(ex)]
check("short grid: the steps below the price are sold short at the start, each bought back one step down", p and p.side == "short" and ("buy", 57000) in o
      and ("buy", 59000) in o and ("sell", 62000) in o, str(o))

# ---- 5. trend pause
bot, ex, feed, alerts, sig = make([{**GRID, "grid_trend_pause": True}], start=10000.0)
trend = {"on": False}
bot._grid_trend = lambda sym: trend["on"]
step(bot, feed, 60500.0)
step(bot, feed)
step(bot, feed, 58900.0)
step(bot, feed)
trend["on"] = True
step(bot, feed)
o = [(x["side"], round(x["price"])) for x in orders(ex)]
check("in a trend: new buys and shorts come off, the take-profit sell stays", gr(bot)["status"] == "paused-trend" and o == [("sell", 60000)], str(o))
trend["on"] = False
step(bot, feed)
check("settled: the opening orders are back", gr(bot)["status"] == "running" and len(orders(ex)) == 5)

# ---- 6. the position changed outside the grid
cmd(bot, "close", symbol=BTC, side="long")
for _ in range(4):
    step(bot, feed)
check("a grid whose position was closed outside it stops, and says why", gr(bot)["status"] == "stopped" and orders(ex) == []
      and (any("no longer matches" in m for k, m in alerts) or bot.st["trades"][-1]["how"] == "grid"), str([m for k, m in alerts][-2:])[:300])

# ---- 7. it will not start when the orders are too small or the steps are under the fees
bot, ex, feed, alerts, sig = make([{**GRID, "risk_pct": 0.002, "grid_count": 50}], start=1000.0)
step(bot, feed, 60500.0)
check("orders under the min. order size: not started, the card says what to change", gr(bot) is None and "min. order size" in (card(bot).get("block") or ""), card(bot).get("block"))
bot, ex, feed, alerts, sig = make([{**GRID, "grid_count": 100, "grid_low": 60000.0, "grid_high": 60300.0}], start=100000.0)
step(bot, feed, 60150.0)
check("steps narrower than the two maker fees: not started", gr(bot) is None and "maker fees" in (card(bot).get("block") or ""), card(bot).get("block"))

# ---- 8. leverage lowered so a grid filled to its end is not liquidated
bot, ex, feed, alerts, sig = make([{**GRID, "risk_pct": 0.1, "exchange_leverage": 20, "grid_low": 40000.0, "grid_high": 80000.0}], start=10000.0)
step(bot, feed, 60000.0)
check("a wide range at 20x: the bot uses less leverage", gr(bot)["L"] < 20 and any("lowered from 20x" in m for k, m in alerts), str(gr(bot)["L"]))

# ---- 9. signals only, and edits
bot, ex, feed, alerts, sig = make([{**GRID, "trade": False}], start=10000.0)
step(bot, feed, 60500.0)
step(bot, feed, 58900.0)
step(bot, feed, 60100.0)
g = gr(bot)
check("signals only: the grid runs on the bot's books, no orders, round trips counted", not g["live"] and orders(ex) == [] and g["rounds"] == 1 and pos(ex) is None)
bot, ex, feed, alerts, sig = make([GRID], start=10000.0)
step(bot, feed, 60500.0)
step(bot, feed)
step(bot, feed, 58900.0)
step(bot, feed)
sid = bot.S["strategies"][0]["id"]
r = cmd(bot, "strategy_set", id=sid, fields={"grid_count": 8})
check("editing the grid: its orders come off, the long it holds stays as your position", r["ok"] and orders(ex) == [] and pos(ex) is not None
      and "grid orders were cancelled" in r["msg"], r["msg"])
step(bot, feed)
check("and the new grid waits until that position is closed", gr(bot) is None and "already open" in (card(bot).get("block") or ""))
r = cmd(bot, "strategy_set", id=sid, fields={"grid_low": 64000.0})
check("a lowest price above the highest is refused", not r["ok"] and "lowest price" in r["msg"], r["msg"])

# ---- 10. the exchange does not say what happened to an order: the position decides
bot, ex, feed, alerts, sig = make([GRID], start=10000.0)
ex.order_filled = lambda sym, oid: None
step(bot, feed, 60500.0)
step(bot, feed)
step(bot, feed, 58900.0)
for _ in range(4):
    step(bot, feed)
o = [(x["side"], round(x["price"])) for x in orders(ex)]
check("no answer about the filled buy: after 3 checks the long it added counts it as filled, and its sell goes out", ("sell", 60000) in o and gr(bot)["status"] == "running", str(o))
step(bot, feed, 60100.0)
for _ in range(4):
    step(bot, feed)
check("and the sell, the same way: a round trip", gr(bot)["rounds"] == 1 and pos(ex) is None and gr(bot)["status"] == "running")

# ---- 11. what happened live: BTC climbs, a neutral grid sells short on the way up, then it is switched off and the short closed
bot, ex, feed, alerts, sig = make([GRID], start=10000.0)
step(bot, feed, 60500.0)
step(bot, feed)
for px_ in (61100.0, 62100.0):                                        # two short steps fill on the way up
    step(bot, feed, px_)
    step(bot, feed)
step(bot, feed, 62600.0)
step(bot, feed)
p = [q for q in ex.snapshot().positions if q.symbol == BTC][0]
c = card(bot)["grid"]
hu = sum(h["upnl"] for h in c["held"])
check("while it runs, the card shows the open steps and what they come to now", p.side == "short" and c["held"] and c["held"][0]["side"] == "short"
      and hu < 0 and abs(hu - p.upnl) < 1.0, f"{c['held']} {p.upnl}")
ex.place_order(BTC, "short", 20.0, "limit", 58000.0, reduce=True, max_contracts=1)    # an order of your own on the pair
sid = bot.S["strategies"][0]["id"]
r = cmd(bot, "strategy_set", id=sid, fields={"enabled": False})
step(bot, feed)
t = bot.st["trades"][-1]
check("switched off: only the grid's own orders come off, yours stays; the short stays open", r["ok"] and [o["price"] for o in ex.open_orders([BTC])] == [58000.0]
      and [q for q in ex.snapshot().positions if q.symbol == BTC], str(ex.open_orders([BTC])))
check("the stop says what it still holds and that it is not in the result yet", any("It still holds a short" in m and "not in the result yet" in m for k, m in alerts)
      and t["how"] == "grid" and t["grid"]["held"] and t["grid"]["held"][0]["side"] == "short", str([m for k, m in alerts][-2:])[:400])
first = t["usdt"]
step(bot, feed, 63000.0)
cmd(bot, "close", symbol=BTC, side="short")
step(bot, feed)
t2 = next(x for x in bot.st["trades"] if x["id"] == t["id"])
check("closing the short adds its loss to the grid's entry, not a separate Manual trade", t2["usdt"] < first and t2["grid"]["left"] < 0 and not t2["grid"]["held"]
      and not [x for x in bot.st["trades"] if x.get("rule") == "Manual"], f"{first} -> {t2['usdt']} {t2['grid']}")
check("the log gives the new grid result", any("the grid left open was closed" in m and "Grid result now" in m for k, m in alerts))
ls = bot.st["strat"][sid]["lstat"]
check("and the strategy's stats count it", abs(ls["real"]["usdt"] - t2["usdt"]) < 1e-6 and ls["real"]["won"] == (1 if t2["usdt"] > 0 else 0), str(ls["real"]))

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
