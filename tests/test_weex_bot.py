"""How the bot behaves on an exchange where it cannot move money out (WEEX in this version).
Run:  python tests/test_weex_bot.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import core
from tb.exchange import PaperExchange

DAY = 86400
SYM = "BTC/USDT:USDT"


class Feed:
    def __init__(self, series):
        self.series, self.i = series, 0

    def now(self):
        return (self.i + 1) * DAY

    def closed_candles(self, symbol, timeframe, limit=300):
        px = self.series[symbol][: self.i + 1]
        return [(k * DAY * 1000, p) for k, p in enumerate(px)][-limit:]

    def last_price(self, symbol):
        return self.series[symbol][min(self.i, len(self.series[symbol]) - 1)]

    def contract_size(self, symbol):
        return 0.0001                                   # WEEX: one contract here is one step of the coin


def make(prices, mode="paper", **over):
    cfg = core.merge(core.DEFAULTS, {"mode": mode, "account": {"base_stake_usdt": 1000.0}, "strategy": {"refresh_seconds": 0},
                                     "fees": {"taker": 0.00055, "maker": 0.00018}})
    cfg = core.validate(core.merge(cfg, over))
    feed = Feed({SYM: prices})
    ex = PaperExchange(feed, start_usdt=1000.0, fee=0.00055, maker=0.00018, name="WEEX", can_bank=False)
    alerts = []
    bot = core.Bot(cfg, ex, os.path.join(tempfile.mkdtemp(), "state.json"), notify=lambda k, m: alerts.append((k, m)), clock=feed.now)
    return bot, ex, feed, alerts


def run(bot, feed, upto):
    while feed.i < upto:
        feed.i += 1
        for _ in range(3):
            bot.step()


ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


flat = [100.0] * 40
up = [100.0 * 1.01 ** k for k in range(1, 80)]

bot, ex, feed, alerts = make(flat + up)
run(bot, feed, 45)
snap = ex.snapshot()
check("the strategy trades on the WEEX-style account, in whole steps", len(snap.positions) == 1 and snap.positions[0].contract_size == 0.0001
      and snap.positions[0].contracts == int(snap.positions[0].contracts), str(snap.positions))
check("status names the exchange and says money is not moved there", bot.status["exchange"] == "WEEX" and bot.status["can_bank"] is False
      and "not transferred automatically on WEEX" in bot.status["bank_to"], bot.status["bank_to"])
while feed.i < 40 + 78 and not bot.st.get("hold"):
    feed.i += 1
    bot.step()
hold, snap = bot.st.get("hold"), ex.snapshot()
check("goal reached: positions are closed and the bot pauses instead of moving money", bool(hold) and hold["reason"] == "goal" and not snap.positions
      and bot.S["paused"] and bot.st["bank_job"] is None, str(hold))
check("the amount above the base stake is reported, nothing is recorded as banked", 450 < hold["usdt"] < 600 and bot.st["banked"] == []
      and bot.st["banked_total_usdt"] == 0 and ex.s["spot"] == {} and ex.s["withdrawn"] == [], str(hold))
msg = [m for k, m in alerts if k == "bank"]
check("one alert tells you what to do", len(msg) == 1 and "Transfer it yourself in the WEEX app" in msg[0] and "press Resume" in msg[0], str(msg))
n_events, eq = len(bot.st["events"]), snap.equity
for _ in range(6):
    feed.i += 1
    bot.step()
check("while it waits: no new trades, no repeated alerts, the money stays put", not ex.snapshot().positions and len([m for k, m in alerts if k == "bank"]) == 1
      and abs(ex.snapshot().equity - eq) < 1e-9 and bot.status["hold"] is not None)

ex.s["wallet"] = 1700.0                                  # well above the goal, and nothing was moved out
r = bot.command("resume", {})
bot.step()
check("Resume with the money still there: the goal still stands, so it pauses again and says so", r["ok"] and bot.S["paused"] and bool(bot.st.get("hold"))
      and len([m for k, m in alerts if k == "bank"]) == 2 and not ex.snapshot().positions)

ex.s["wallet"] = 1000.0                                  # the user moved the profit out in the WEEX app
bot.command("resume", {})
check("Resume after moving the money: the high restarts from what is in the account", bot.st["hwm"] == 1000.0 and bot.st.get("hold") is None)
run(bot, feed, feed.i + 3)
snap = ex.snapshot()
check("trading continues from the base stake, and the old high does not trip the floor", not bot.S["paused"] and len(snap.positions) == 1
      and "floor" not in [e["kind"] for e in bot.st["events"]] and snap.equity < 1200, f"{snap.equity:.0f} {bot.S['paused']}")

# ---- floor: same pause-and-report, plus the usual cooldown
rise = [100.0 * 1.01 ** k for k in range(1, 21)]
drop = [rise[-1] * (1 - 0.03 * k) for k in range(1, 9)]
bot, ex, feed, alerts = make(flat + rise + drop + [drop[-1]] * 3)
run(bot, feed, 60)
while feed.i < 68 and not bot.st.get("hold") and "floor" not in [e["kind"] for e in bot.st["events"]]:
    feed.i += 1
    for _ in range(3):
        bot.step()
kinds = [e["kind"] for e in bot.st["events"]]
check("floor: positions closed; with profit left above the base stake the bot pauses and reports", "floor" in kinds and not ex.snapshot().positions
      and bot.st["bank_job"] is None and (bot.st.get("hold") or ex.snapshot().wallet - 1000 < bot.S["bank"]["min_bank_usdt"]), str(bot.st.get("hold")))
check("floor: the cooldown is set as on any exchange", bot.st["cooldown_until"] > feed.now())

# ---- dry run words it the same way
bot, ex, feed, alerts = make(flat + up, mode="dry_run")
ex.s["wallet"] = 1600.0
bot.step()
d = [m for k, m in alerts if k == "goal"]
check("dry run: the goal message says it would pause and leave the money for you to move", len(d) == 1 and "[read-only]" in d[0] and "pause, leaving about 600.00 USDT" in d[0], str(d))

sys.exit(0 if ok else 1)
