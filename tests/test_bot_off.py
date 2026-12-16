"""The master switch: with the bot off, its checks only read the account. Nothing is placed, moved, cancelled or closed,
and it can be turned on again from the app. Run:  python tests/test_bot_off.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # the same practice harness: make, step, cmd, pos, check, LADDER
from tb import core, dashboard                                                  # noqa: E402


def orders(ex, sym=BTC):
    return ex.open_orders([sym])


def lad_of(bot):
    for v in bot.st["strat"].values():
        if v.get("lad"):
            return v["lad"]
    return None


# ---- 1. off before anything is open: a signal that would open a trade opens nothing
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), start=10000.0)          # 5 of 7 up: the ladder wants a long
r = cmd(bot, "bot_off")
check("Turn off is accepted and says what stops", r["ok"] and "OFF" in r["msg"] and "places, moves and cancels nothing" in r["msg"], r["msg"])
check("a phone alert goes out", any("turned OFF" in m for k, m in alerts), str(alerts[-1:]))
for _ in range(5):
    step(bot, feed)
check("off: the signal opens no position and places no order", pos(ex) is None and orders(ex) == [] and lad_of(bot) is None)
check("off: the status says so, and still shows the account", bot.status["off"] is True and bot.status["equity"] == 10000.0 and bot.status["positions"] == [])
r = cmd(bot, "bot_off")
check("a second Turn off is refused", not r["ok"] and "already off" in r["msg"], r["msg"])
r = cmd(bot, "bot_on")
check("Turn on is accepted", r["ok"] and "ON" in r["msg"] and bot.status["off"] is False, r["msg"])
step(bot, feed); step(bot, feed)
check("on: the same signal now opens the long with its TP and DCA orders", pos(ex) is not None and pos(ex).side == "long" and len(orders(ex)) == 5, str(len(orders(ex))))
r = cmd(bot, "bot_on")
check("a second Turn on is refused", not r["ok"] and "already on" in r["msg"], r["msg"])

# ---- 2. off with a position open: nothing is moved, cancelled or closed, whatever the price does
lad = lad_of(bot)
tp0, lv = lad["tp"], list(lad["levels"])
before = sorted((o["side"], round(o["price"], 6)) for o in orders(ex))
p0 = pos(ex)
cmd(bot, "bot_off")
step(bot, feed, lv[0] * 0.999)                                                    # the price falls through DCA order 1: the exchange fills it
for _ in range(3):
    step(bot, feed)
p1 = pos(ex)
left = sorted((o["side"], round(o["price"], 6)) for o in orders(ex))
check("off: an order already on the exchange still fills there", abs(p1.notional / p0.notional - 2) < 0.06, f"{p0.notional:.0f} -> {p1.notional:.0f}")
check("off: the bot does not move the TP after that fill and re-places nothing",
      [x for x in left if x[0] == "sell"] == [x for x in before if x[0] == "sell"] and len(left) == len(before) - 1 and lad_of(bot)["rungs"] == 1, str(left))
check("off: the app still shows the position and its orders as they are on the exchange",
      len(bot.status["positions"]) == 1 and abs(bot.status["positions"][0]["notional"] - p1.notional) < 1 and len(bot.status["positions"][0]["orders"]) == len(left))
cmd(bot, "bot_on")
step(bot, feed); step(bot, feed)
sells = [o for o in orders(ex) if o["side"] == "sell"]
check("on: the bot catches up: the fill is counted and the TP moves to the new avg. entry price",
      lad_of(bot)["rungs"] == 2 and len(sells) == 1 and abs(sells[0]["price"] / (pos(ex).entry * (1 + lad_of(bot)["tpf"])) - 1) < 3e-4, str(sells))

# a position that closes on the exchange while the bot is off is filed when it is turned on
tp1 = lad_of(bot)["tp"]
cmd(bot, "bot_off")
n_tr = len(bot.st["trades"])
step(bot, feed, tp1 * 1.001)                                                      # the TP limit fills on the exchange
step(bot, feed)
check("off: the TP fills on the exchange; the bot files nothing and cancels nothing", pos(ex) is None and len(bot.st["trades"]) == n_tr and len(orders(ex)) >= 1 and lad_of(bot) is not None)
cmd(bot, "bot_on")
sig["votes"] = (0, 0)
step(bot, feed); step(bot, feed)
check("on: the trade is filed as closed at its TP and the leftover DCA orders are cancelled",
      len(bot.st["trades"]) == n_tr + 1 and bot.st["trades"][-1]["how"] == "target" and orders(ex) == [] and lad_of(bot) is None, str(bot.st["trades"][-1:])[:200])

# ---- 3. off: the account TP, the trailing stop and the position limits do not act
bot, ex, feed, alerts, sig = make([], votes=(0, 0), start=10000.0, guard={"goal_multiple": 1.05, "floor_arm_multiple": 1.02, "floor_trail_pct": 0.01})
step(bot, feed)
cmd(bot, "order", symbol=BTC, side="long", type="market", margin=1500, leverage=10)        # 15,000 USDT long
step(bot, feed)
e = pos(ex).entry
cmd(bot, "bot_off")
step(bot, feed, e * 1.05)                                                         # equity about +7%: past the account TP of +5%
step(bot, feed)
check("off: equity past the account TP closes nothing", pos(ex) is not None and not bot.st["bank_job"] and not bot.st["banked"] and not bot.st.get("hold"),
      f"equity {ex.snapshot().equity:.0f}")
step(bot, feed, e * 1.0)                                                          # ... and back down: far more than the 1% callback from that peak
step(bot, feed)
check("off: a fall that would set off the trailing stop closes nothing", pos(ex) is not None and "floor" not in [x["kind"] for x in bot.st["events"]])
cmd(bot, "bot_on")
step(bot, feed); step(bot, feed)
check("on after that fall: the trailing stop measures from the equity now, so it does not fire on the spot",
      pos(ex) is not None and "floor" not in [x["kind"] for x in bot.st["events"]] and abs(bot.st["hwm"] - ex.snapshot().equity) < 1.0, f"{bot.st['hwm']:.0f}")
bot, ex, feed, alerts, sig = make([], votes=(0, 0), start=10000.0)                # limits of 2x the account
step(bot, feed)
cmd(bot, "bot_off")
ex.prepare_symbol(BTC, 20)
ex.open_position(BTC, "long", 60000.0)                                            # 6x the account, opened on the exchange itself
for _ in range(3):
    step(bot, feed)
check("off: a position over the limits is not reduced", pos(ex).notional > 59000, f"{pos(ex).notional:.0f}")
cmd(bot, "bot_on")
for _ in range(3):
    step(bot, feed)
check("on: it is reduced to the limit", pos(ex).notional < 22000, f"{pos(ex).notional:.0f}")

# ---- 4. off: your own taps still work; the two that need the bot's checks are refused
bot, ex, feed, alerts, sig = make([LADDER], votes=(0, 0), unit=0.005, start=10000.0)
step(bot, feed)
cmd(bot, "bot_off")
r = cmd(bot, "order", symbol=BTC, side="long", type="market", margin=100, leverage=10)
check("off: a manual order still goes out, and the message says the bot will not follow it up", r["ok"] and pos(ex) is not None and "The bot is off" in r["msg"], r["msg"])
step(bot, feed)
c = bot.status["positions"][0]
check("off: no DCA + TP plan is offered", c["plan"] is None)
r = cmd(bot, "hand_ladder", symbol=BTC, side="long")
check("off: DCA + TP is refused", not r["ok"] and "the bot is off" in r["msg"], r["msg"])
r = cmd(bot, "cash_out")
check("off: Take profit now is refused", not r["ok"] and "the bot is off" in r["msg"] and not bot.st["bank_job"], r["msg"])
r = cmd(bot, "order", symbol=BTC, side="long", type="limit", margin=50, leverage=10, price=feed.px[BTC] * 0.9)
step(bot, feed)
shown = bot.status["positions"][0]["orders"]                                     # the app's own list, refreshed while the bot is off
r2 = cmd(bot, "order_cancel", symbol=BTC, id=shown[0]["id"]) if shown else {"ok": False, "msg": "the order is not listed"}
check("off: a limit order can be placed and cancelled", r["ok"] and r2["ok"] and orders(ex) == [], f"{r['msg']} / {r2['msg']}")
r = cmd(bot, "close", symbol=BTC, side="long")
check("off: Close still closes", r["ok"] and pos(ex) is None, r["msg"])
cmd(bot, "order", symbol=BTC, side="short", type="market", margin=100, leverage=10)
cmd(bot, "order", symbol=ETH, side="long", type="market", margin=100, leverage=5)
r = cmd(bot, "close_all")
check("off: Close all still closes everything", r["ok"] and ex.snapshot().positions == [], r["msg"])
r = cmd(bot, "settings_set", {"guard": {"max_account_leverage": 3.0}}) if False else bot.command("settings_set", {"guard": {"max_account_leverage": 3.0}})
check("off: settings can still be changed", r["ok"] and bot.S["guard"]["max_account_leverage"] == 3.0 and bot.S["off"] is True, r["msg"])

# ---- 5. it stays off across a restart, and pause is kept apart from it
bot, ex, feed, alerts, sig = make([LADDER], votes=(5, 0), start=10000.0)
cmd(bot, "pause")
cmd(bot, "bot_off")
bot.save()
bot2 = core.Bot(bot.cfg, ex, bot.path, notify=lambda k, m: None, clock=feed.now)
bot2._fast = bot._fast
for _ in range(3):
    step(bot2, feed)
check("after a restart the bot is still off and does nothing", bot2.status["off"] is True and pos(ex) is None)
r = cmd(bot2, "bot_on")
for _ in range(3):
    step(bot2, feed)
check("turned on while strategies are paused: it says so, and they stay paused", r["ok"] and "still paused" in r["msg"] and pos(ex) is None and bot2.status["paused"] is True, r["msg"])
cmd(bot2, "resume")
step(bot2, feed); step(bot2, feed)
check("Resume: the strategy trades again", pos(ex) is not None)
bot, ex, feed, alerts, sig = make([LADDER], mode="dry_run", start=10000.0)
r = cmd(bot, "bot_off")
step(bot, feed)
check("read-only mode: the switch works there too", r["ok"] and bot.status["off"] is True)
check("the app may send both commands", {"bot_off", "bot_on"} <= dashboard.COMMANDS)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
