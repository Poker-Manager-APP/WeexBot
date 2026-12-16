"""Advisor: the bot only reads. Each signal ladder's signals go to your phone when they agree; nothing is placed, moved,
cancelled or closed. Run:  python tests/test_advisor.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # the same practice harness: make, step, cmd, pos, check, LADDER
from tb import core, dashboard                                                  # noqa: E402


def sigs(alerts):
    return [m for k, m in alerts if k == "signal"]


def lad_of(bot):
    for v in bot.st["strat"].values():
        if v.get("lad"):
            return v["lad"]
    return None


# ---- 1. Advisor on: a signal opens nothing and sends a message
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), start=10000.0)
feed.closed_candles = lambda s, tf, limit=300: [[i, 59000.0 + 1000.0 * (i % 2)] for i in range(96)] if tf == "15m" else []    # 24 h range 59,000 to 60,000
r = cmd(bot, "advisor_on")
check("Advisor on is accepted and says what it does", r["ok"] and "ON" in r["msg"] and "places, moves and cancels no orders" in r["msg"], r["msg"])
check("the switch is in the app's command list and in the status", "advisor_on" in dashboard.COMMANDS and "advisor_off" in dashboard.COMMANDS and bot.status["advisor"] is True)
step(bot, feed); step(bot, feed)
check("no signal agreeing: no message", sigs(alerts) == [])
sig["votes"] = (5, 1)
step(bot, feed, 59900.0)
m = sigs(alerts)
check("5 of 7 up: one message, with side, votes, price and the place in the 24 h range", len(m) == 1 and "BTCUSDT LONG: 5 of 7 signals agree" in m[0] and "Price 59,900" in m[0]
      and "price at 90% of it, near the top" in m[0] and "Advisor: no order placed" in m[0], str(m))
check("it names the signals against and the neutral ones", "Against: " + NAMES[5] in m[0] and "Neutral: " + NAMES[6] in m[0], m[0] if m else "")
check("nothing is opened, on the exchange or on the books", pos(ex) is None and ex.open_orders([BTC]) == [] and lad_of(bot) is None)
check("the strategy card shows the signals and the last message", bot.status["strategies"][0]["fastsig"]["up"] == 5 and bot.status["strategies"][0]["salert"]["dir"] == 1)
for _ in range(10):
    step(bot, feed)
check("still agreeing: no repeat", len(sigs(alerts)) == 1)

# ---- 2. repeats and the other side
sig["votes"] = (4, 0)
step(bot, feed, minutes=5)
sig["votes"] = (5, 0)
step(bot, feed, minutes=5)
check("the agreement breaks and returns within 30 minutes: no repeat", len(sigs(alerts)) == 1)
sig["votes"] = (0, 5)
step(bot, feed, 59100.0)
m = sigs(alerts)
check("the signals turn to short: a message at once, also for a long-only strategy", len(m) == 2 and "BTCUSDT SHORT: 5 of 7" in m[1] and "near the bottom" in m[1], str(m[-1:]))
sig["votes"] = (0, 0)
step(bot, feed, minutes=31)
sig["votes"] = (5, 0)
step(bot, feed)
check("long again after more than 30 minutes and a break: a new message", len(sigs(alerts)) == 3 and "LONG" in sigs(alerts)[-1])
sig["fresh"] = False
sig["votes"] = (0, 6)
step(bot, feed, minutes=40)
check("candles not current: no message", len(sigs(alerts)) == 3)
sig["fresh"] = True

# ---- 3. what Advisor blocks, and what still works
r = cmd(bot, "hand_ladder", symbol=BTC, side="long", tp=1, key="x")
check("DCA + TP on a manual position is refused while Advisor is on", not r["ok"] and "Advisor is on" in r["msg"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=50, leverage=10)
step(bot, feed)
check("an order you place yourself still goes through, and nothing is added to it", r["ok"] and "Advisor is on" in r["msg"] and pos(ex) is not None
      and [o for o in ex.open_orders([BTC]) if o["reduce"]] == [] and bot.status["positions"][0].get("plan") is None, r["msg"])

# ---- 4. off overrides Advisor; Advisor off: the bot trades again
cmd(bot, "bot_off")
n = len(sigs(alerts))
sig["votes"] = (6, 0)
step(bot, feed, minutes=60); step(bot, feed)
check("the bot switched off sends no signal messages", len(sigs(alerts)) == n)
cmd(bot, "bot_on")
r = cmd(bot, "advisor_off")
check("Advisor off is accepted", r["ok"] and "trades again" in r["msg"] and bot.status["advisor"] is False, r["msg"])
check("turning it off twice says so", not cmd(bot, "advisor_off")["ok"])

bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), start=10000.0)
cmd(bot, "advisor_on")
step(bot, feed); step(bot, feed)
cmd(bot, "advisor_off")
step(bot, feed); step(bot, feed)
check("after Advisor off, a signal opens a trade the normal way", pos(ex) is not None and lad_of(bot) is not None and lad_of(bot)["live"])

# ---- 5. a trade already open when Advisor is turned on: its orders stay, nothing is moved
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), start=10000.0)
step(bot, feed); step(bot, feed)
ids = sorted(o["id"] for o in ex.open_orders([BTC]))
cmd(bot, "advisor_on")
step(bot, feed, minutes=5); step(bot, feed, minutes=5)
check("the open trade's TP and DCA orders stay on the exchange, untouched", ids and sorted(o["id"] for o in ex.open_orders([BTC])) == ids and pos(ex) is not None)
check("Advisor is kept across a restart", core.Bot(bot.cfg, ex, bot.path, clock=feed.now).S.get("advisor") is True if hasattr(bot, "path") else bot.S["advisor"] is True)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
