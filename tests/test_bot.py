"""Rule tests against the simulated exchange. Run:  python tests/test_bot.py"""
import copy
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import core, strategy
from tb.exchange import PaperExchange, ReadOnly

DAY = 86400
SYM = "BTC/USDT:USDT"


class Feed:
    """Scripted daily prices. `i` is the index of the candle that has just closed."""

    def __init__(self, series):
        self.series, self.i = series, 0          # {symbol: [close, ...]}

    def now(self):
        return (self.i + 1) * DAY

    def closed_candles(self, symbol, timeframe, limit=300):
        px = self.series[symbol][: self.i + 1]
        return [(k * DAY * 1000, p) for k, p in enumerate(px)][-limit:]

    def last_price(self, symbol):
        return self.series[symbol][min(self.i, len(self.series[symbol]) - 1)]

    def contract_size(self, symbol):
        return 0.001


def make(prices, extra=None, **over):
    cfg = core.merge(core.DEFAULTS, {"mode": "paper", "account": {"base_stake_usdt": 1000.0},
                                     "strategy": {"refresh_seconds": 0}, "bank": {"destination": "external", "address": "So1anaAddr3ssForTests1111111111111111111111"}})
    cfg = core.validate(core.merge(cfg, over))
    series = {SYM: prices}
    series.update(extra or {})
    feed = Feed(series)
    ex = PaperExchange(feed, start_usdt=1000.0)
    path = os.path.join(tempfile.mkdtemp(), "state.json")
    alerts = []
    bot = core.Bot(cfg, ex, path, notify=lambda k, m: alerts.append((k, m)), clock=feed.now)
    return bot, ex, feed, alerts, path, cfg


def run(bot, feed, upto, steps_per_day=3):
    while feed.i < upto:
        feed.i += 1
        for _ in range(steps_per_day):
            bot.step()


def kinds(bot):
    return [e["kind"] for e in bot.st["events"]]


ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


# flat for 40 days (EMAs equal -> no position), then a steady climb: the trend signal turns long
flat = [100.0] * 40
up = [100.0 * 1.01 ** k for k in range(1, 80)]

# ---- 1. entry sizing
bot, ex, feed, alerts, path, cfg = make(flat + up)
run(bot, feed, 39)
check("no position while the trend signal is flat", not ex.s["positions"])
run(bot, feed, 41)
snap = ex.snapshot()
check("opens one long when the signal turns up", len(snap.positions) == 1 and snap.positions[0].side == "long")
check("entry size is 1.5x the account", abs(snap.positions[0].notional / snap.equity - 1.5) < 0.03, f"{snap.positions[0].notional / snap.equity:.3f}")
n_orders = ex.s["orders"]
run(bot, feed, 45)
check("does not re-order while the signal is unchanged", ex.s["orders"] == n_orders)

# ---- 2. goal: close everything, bank what is above the base stake, withdraw, re-enter at base size
run(bot, feed, 118)
banks = bot.st["banked"]
check("goal reached at least once on the climb", len(banks) >= 1 and banks[0]["reason"] == "goal")
first = banks[0]
check("banked amount is the profit above the base stake", 480 < first["usdt"] < 560, f"{first['usdt']:.2f}")
check("converted and withdrawn to the external address", len(ex.s["withdrawn"]) >= 1 and ex.s["withdrawn"][0]["code"] == "USDC"
      and ex.s["withdrawn"][0]["network"] == "SOL" and abs(ex.s["withdrawn"][0]["amount"] - first["usdt"] * 0.999) < 0.02)
check("spot wallet is empty after the withdrawal", ex.s["spot"].get("USDC", 0) < 0.01 and ex.s["spot"].get("USDT", 0) < 0.01)
check("an alert was sent for the cash-out", any(k == "bank" for k, _ in alerts))
snap = ex.snapshot()
check("strategy re-entered after the cash-out", len(snap.positions) == 1)
check("trading bankroll went back to roughly the base stake after banking",
      all(b["usdt"] > 0 for b in banks) and snap.equity < 1000 * cfg["guard"]["goal_multiple"])
total_out = sum(w["amount"] for w in ex.s["withdrawn"])
check("money conserved: equity + withdrawn ~ start + trading result", snap.equity + total_out > 1000)

# ---- 3. floor: after the high arms it, a 20% fall closes everything and pauses entries
rise = [100.0 * 1.01 ** k for k in range(1, 21)]                 # +22% -> equity about +33%: armed, below the 1.5x goal
drop = [rise[-1] * (1 - 0.03 * k) for k in range(1, 9)]          # slides 24%
after = [drop[-1]] * 3
bot, ex, feed, alerts, path, cfg = make(flat + rise + drop + after)
run(bot, feed, 40 + 20)
check("floor is armed after the account's high passes 1.2x", bot.status["floor"] is not None and not bot.st["banked"], f"{bot.status['equity']:.0f}")
high = bot.st["hwm"]
while feed.i < 40 + 20 + 8 and "floor" not in kinds(bot):       # step a day at a time until the floor fires
    feed.i += 1
    for _ in range(3):
        bot.step()
ev = [e for e in bot.st["events"] if e["kind"] == "floor"]
check("floor fired on the slide", len(ev) == 1)
check("everything is closed after the floor", not ex.snapshot().positions)
check("profit above the base stake was banked on the floor", len(bot.st["banked"]) == 1 and bot.st["banked"][0]["reason"] == "floor"
      and bot.st["banked"][0]["usdt"] > 0, str(bot.st["banked"]))
kept = ex.snapshot().equity + sum(w["amount"] for w in ex.s["withdrawn"])
check("kept at least 75% of the high (20% trail, checked once a day)", kept > 0.75 * high, f"kept {kept:.0f} of high {high:.0f}")
check("cooldown is set", bot.st["cooldown_until"] > feed.now())
n = ex.s["orders"]
bot.step()
check("no new entry during the cooldown", ex.s["orders"] == n and not ex.snapshot().positions)

# ---- 3b. the trailing stop switched off: the same rise and slide closes nothing; switched on later, it measures from that moment
bot, ex, feed, alerts, path, cfg = make(flat + rise + drop + after, guard={"floor_on": False})
run(bot, feed, 40 + 20)
check("trailing stop off: the status says so and shows no stop level, even above the activation level",
      bot.status["floor_on"] is False and bot.status["floor"] is None and bot.st["hwm"] >= 1000 * cfg["guard"]["floor_arm_multiple"], f"{bot.st['hwm']:.0f}")
run(bot, feed, 40 + 20 + 8)
check("trailing stop off: the slide that fired it before does not fire it (no close-all, no cooldown)", "floor" not in kinds(bot) and not bot.st["banked"]
      and bot.st["cooldown_until"] <= feed.now() and not bot.st.get("hold"), str(kinds(bot)[-3:]))
peak, eq = bot.st["hwm"], ex.snapshot().equity
check("(the account is now more than the callback rate under its peak)", eq < peak * (1 - cfg["guard"]["floor_trail_pct"]), f"{eq:.0f} vs peak {peak:.0f}")
r = bot.command("settings_set", {"guard": {"floor_on": True}})
check("turning it on is accepted and says where it measures from", r["ok"] and "Account trailing stop: Off -> On" in r["msg"] and "equity as it is now" in r["msg"], r["msg"])
for _ in range(3):
    bot.step()
check("turned on under the old peak: it does not fire, the peak is the equity at that moment",
      "floor" not in kinds(bot) and abs(bot.st["hwm"] - ex.snapshot().equity) < 1e-6 and bot.st["hwm"] < peak and bot.status["floor_on"] is True
      and bot.st["cooldown_until"] <= feed.now(), f"{bot.st['hwm']:.0f}")
r = bot.command("settings_set", {"guard": {"floor_on": False}})
check("turning it off is accepted", r["ok"] and "Account trailing stop: On -> Off" in r["msg"] and bot.S["guard"]["floor_on"] is False, r["msg"])
bot, ex, feed, alerts, path, cfg = make(flat + rise + drop + after, guard={"floor_on": False})
run(bot, feed, 40 + 20)                                           # at the top of the rise, above the activation level
bot.command("settings_set", {"guard": {"floor_on": True}})
bot.step()
top = bot.st["hwm"]
check("turned on at the top: the stop level shows, the callback rate under the equity at that moment",
      abs(top - ex.snapshot().equity) < 1e-6 and abs(bot.status["floor"] - top * (1 - cfg["guard"]["floor_trail_pct"])) < 1e-6, f"{top:.0f}")
while feed.i < 40 + 20 + 8 and "floor" not in kinds(bot):       # a day at a time until it fires
    feed.i += 1
    for _ in range(3):
        bot.step()
check("... and the slide fires it: everything closed, cooldown set", "floor" in kinds(bot) and not ex.snapshot().positions and bot.st["cooldown_until"] > feed.now(), str(kinds(bot)[-3:]))

# settings while it is off: its own numbers are not checked, and are checked again when it is turned on
bot, ex, feed, alerts, path, cfg = make(flat * 3, strategy={"enabled": False}, guard={"floor_on": False})
r = bot.command("settings_set", {"guard": {"goal_multiple": 1.1}})
check("off: an account TP below the saved activation level is accepted", r["ok"] and bot.S["guard"]["goal_multiple"] == 1.1, r["msg"])
r = bot.command("settings_set", {"guard": {"floor_on": True}})
check("on again with an activation level above the account TP: refused, in words, and it stays off",
      r["ok"] is False and "trailing stop must start at a profit above 0% and below the account TP" in r["msg"] and bot.S["guard"]["floor_on"] is False, r["msg"])
r = bot.command("settings_set", {"guard": {"floor_on": True, "floor_arm_multiple": 1.05}})
check("on with an activation level that fits: accepted", r["ok"] and bot.S["guard"]["floor_on"] is True and bot.S["guard"]["floor_arm_multiple"] == 1.05, r["msg"])
check("the line that confirms a change gives profit levels as % gains", "Trailing stop starts at: +20% -> +5%" in r["msg"], r["msg"])
r = bot.command("settings_set", {"guard": {"goal_multiple": 2.0, "floor_trail_pct": 0.15, "max_account_leverage": 3.0, "foreign_positions": "alert"}})
check("... and every other setting in the form's own words",
      all(x in r["msg"] for x in ("Account TP: +10% -> +100%", "Trailing stop closes after a fall of: 20% -> 15%", "Max size of all positions: 2x account -> 3x account",
                                  "A manual position over the limits: reduce it to the limit -> only alert me")), r["msg"])
before = dict(bot.S["guard"])
r = bot.command("settings_set", {"guard": {"goal_multiple": 2.0 + 3e-13, "floor_trail_pct": 0.15 - 1e-14, "floor_arm_multiple": 1 + 5 / 100}})
check("a form sent back untouched changes nothing, even when a % comes back a hair off", r["ok"] and r["msg"] == "nothing applied now" and bot.S["guard"] == before, r["msg"])
r = bot.command("settings_set", {"guard": {"goal_multiple": 1.0}})
check("an account TP of +0% is refused in the same terms", r["ok"] is False and "account TP must be a profit above 0%" in r["msg"], r["msg"])
r = bot.command("settings_set", {"guard": {"floor_on": "false"}})
check("the word false from a form means off", r["ok"] and bot.S["guard"]["floor_on"] is False)
bot.command("settings_set", {"guard": {"floor_on": True}})
bot.command("settings_set", {"lock_hours": 24})
r = bot.command("settings_set", {"guard": {"floor_on": False}})
check("with the delay on, turning it off waits like any looser limit", r["ok"] and bot.S["guard"]["floor_on"] is True and len(bot.st["changes"]) == 1
      and "Account trailing stop = Off" in r["msg"], r["msg"])
feed.t0 = getattr(feed, "t0", 0)
bot.st["changes"][0]["at"] = feed.now() - 1
bot.step()
check("... and is off once the delay has passed", bot.S["guard"]["floor_on"] is False and not bot.st["changes"])
r = bot.command("settings_set", {"guard": {"floor_on": True}})
check("with the delay on, turning it on applies at once", r["ok"] and bot.S["guard"]["floor_on"] is True and not bot.st["changes"], r["msg"])

# a state file saved by an earlier version has no such setting: it loads with the trailing stop on, as it was
import json as _json
bot, ex, feed, alerts, path, cfg = make(flat * 3, strategy={"enabled": False})
bot.step(); bot.save()
with open(path) as f:
    old = _json.load(f)
del old["settings"]["guard"]["floor_on"]
with open(path, "w") as f:
    _json.dump(old, f)
bot2 = core.Bot(cfg, ex, path, notify=lambda k, m: None, clock=feed.now)
bot2.step()
check("an earlier version's saved settings load with the trailing stop on", bot2.S["guard"]["floor_on"] is True and bot2.status["floor_on"] is True)

# ---- 4. size cap on a position opened by hand
bot, ex, feed, alerts, path, cfg = make(flat * 3, extra={"ALT/USDT:USDT": [10.0] * 200}, strategy={"enabled": False})
run(bot, feed, 5)
ex.prepare_symbol("ALT/USDT:USDT", 20)
ex.open_position("ALT/USDT:USDT", "long", 6000.0)                # 6x the account by hand
before = ex.snapshot().positions[0].notional
run(bot, feed, 8)
p = ex.snapshot()
check("oversized manual position is cut back to the 2x limit", 1.8 < p.positions[0].notional / p.equity < 2.11, f"{p.positions[0].notional / p.equity:.2f} from {before:.0f}")
check("a cap event was logged", "cap" in kinds(bot))

bot, ex, feed, alerts, path, cfg = make(flat * 3, extra={"ALT/USDT:USDT": [10.0] * 200}, strategy={"enabled": False},
                                        guard={"foreign_positions": "alert"})
run(bot, feed, 5)
ex.prepare_symbol("ALT/USDT:USDT", 20)
ex.open_position("ALT/USDT:USDT", "long", 6000.0)
run(bot, feed, 8)
check("alert-only mode reports but does not touch the position", ex.snapshot().positions[0].notional > 5900 and "cap" in kinds(bot))


# ---- 5. dry-run never sends anything
class NoWrites(PaperExchange):
    def _no(self, *a, **k):
        raise ReadOnly("write attempted in dry-run")
    prepare_symbol = open_position = reduce_position = cancel_all_orders = transfer_to_spot = convert = withdraw = _no


cfg5 = core.validate(core.merge(core.DEFAULTS, {"mode": "dry_run", "account": {"base_stake_usdt": 1000.0}, "strategy": {"refresh_seconds": 0}}))
feed = Feed({SYM: flat + up})
ex = NoWrites(feed, start_usdt=1000.0)
bot = core.Bot(cfg5, ex, None, clock=feed.now)
try:
    run(bot, feed, 60)
    ex.s["wallet"] = 2000.0                                         # as if the account had doubled
    run(bot, feed, 62)
    raised = False
except ReadOnly:
    raised = True
msgs = [e["msg"] for e in bot.st["events"]]
check("dry-run completes without sending an order or moving money", not raised)
check("dry-run reports the entry it would make", any(m.startswith("[read-only]") and "entry signal" in m for m in msgs))
check("dry-run reports the cash-out it would make", any("[read-only]" in m and "transfer about" in m for m in msgs))
check("dry-run reports once per 6 hours, not every loop (2 days, 6 loops -> 2 reports)", sum("transfer about" in m for m in msgs) == 2)

# ---- 6. a failed transfer is retried, and a restart mid-job resumes it
bot, ex, feed, alerts, path, cfg = make(flat + up)
fails = {"n": 2}
real_transfer = ex.transfer_to_spot


def flaky(usdt):
    if fails["n"] > 0:
        fails["n"] -= 1
        raise RuntimeError("exchange timeout")
    return real_transfer(usdt)


ex.transfer_to_spot = flaky
while not bot.st["bank_job"] and feed.i < 118:
    feed.i += 1
    bot.step()
check("cash-out job is waiting at the transfer stage after a failure", bot.st["bank_job"] and bot.st["bank_job"]["stage"] == "transfer", str(bot.st["bank_job"]))
check("the failure raised an alert", any(k == "error" for k, _ in alerts))
bot2 = core.Bot(cfg, ex, path, clock=feed.now)                      # simulated restart: state comes from disk
check("restart picks the job up from disk", bot2.st["bank_job"] and bot2.st["bank_job"]["stage"] == "transfer")
bot2.step()
bot2.step()
check("job completes after the retry", bot2.st["bank_job"] is None and len(bot2.st["banked"]) == 1 and len(ex.s["withdrawn"]) == 1)
check("the amount was transferred exactly once", abs(ex.s["withdrawn"][0]["amount"] - bot2.st["banked"][0]["usdt"] * 0.999) < 0.02)

# ---- 7. under the withdrawal minimum the money stays in the spot wallet
bot, ex, feed, alerts, path, cfg = make(flat + up, bank={"min_withdraw": 5000.0})
run(bot, feed, 118)
check("small amounts stay in spot instead of failing a withdrawal", len(ex.s["withdrawn"]) == 0 and ex.s["spot"].get("USDC", 0) > 400)

# ---- 8. destination = spot never calls withdraw
bot, ex, feed, alerts, path, cfg = make(flat + up, bank={"destination": "spot", "address": ""})
run(bot, feed, 118)
check("spot destination banks without withdrawing", len(bot.st["banked"]) >= 1 and not ex.s["withdrawn"] and ex.s["spot"].get("USDC", 0) > 400)

# ---- 9. config validation
for bad, why in (({"guard": {"goal_multiple": 1.0}}, "goal"), ({"strategy": {"leverage": 5}}, "caps"),
                 ({"bank": {"destination": "external", "address": ""}}, "address"), ({"strategy": {"exchange_leverage": 1}}, "margin")):
    try:
        core.validate(core.merge(core.DEFAULTS, bad))
        check(f"config rejected: {why}", False)
    except ValueError:
        check(f"config rejected: {why}", True)

sys.exit(0 if ok else 1)
