"""The top-10 list on the Strategies tab: one On/Off button per coin. Run:  python tests/test_coins.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import core
from tb.exchange import PaperExchange

DAY = 86400
COINS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ADA", "SUI", "LINK", "PEPE", "AVAX", "LTC"]
sym = lambda c: f"{c}/USDT:USDT"


class Feed:
    """Flat for 40 days, then a steady climb: the trend rule turns long on every coin."""

    def __init__(self):
        self.i, self.calls, self.fail = 0, 0, False
        self.vol = {c: 1e9 * (len(COINS) - k) for k, c in enumerate(COINS)}
        self.px = [100.0] * 40 + [100.0 * 1.01 ** k for k in range(1, 200)]

    def now(self):
        return (self.i + 1) * DAY

    def closed_candles(self, symbol, timeframe, limit=300):
        return [(k * DAY * 1000, p, 10.0) for k, p in enumerate(self.px[: self.i + 1])][-limit:]

    def last_price(self, symbol):
        return self.px[min(self.i, len(self.px) - 1)]

    def contract_size(self, symbol):
        return 0.0001

    def has_symbol(self, symbol):
        return symbol.split("/")[0] in COINS

    def top_markets(self, n=10):
        self.calls += 1
        if self.fail:
            raise ConnectionError("exchange not answering")
        rows = [{"symbol": sym(c), "coin": c, "volume": v, "last": 100.0, "change": 0.01} for c, v in self.vol.items()]
        return sorted(rows, key=lambda r: -r["volume"])[:n]


def make(mode="paper", **over):
    cfg = core.merge(core.DEFAULTS, {"mode": mode, "account": {"base_stake_usdt": 1000.0}, "strategy": {"refresh_seconds": 0, "leverage": 0.3, "exchange_leverage": 2},
                                     "guard": {"max_account_leverage": 2.0, "max_position_leverage": 2.0, "goal_multiple": 50.0}})
    cfg = core.validate(core.merge(cfg, over))
    feed = Feed()
    ex = PaperExchange(feed, start_usdt=1000.0, name="WEEX", can_bank=False)
    bot = core.Bot(cfg, ex, os.path.join(tempfile.mkdtemp(), "state.json"), clock=feed.now)
    return bot, ex, feed


ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


def row(bot, coin):
    return [r for r in bot.status["top"] if r["coin"] == coin][0]


bot, ex, feed = make()
bot.step()
top = bot.status["top"]
check("the list holds the ten futures coins with the most 24-hour volume, biggest first", [r["coin"] for r in top] == COINS[:10] and top[0]["volume"] == 12e9, str([r["coin"] for r in top]))
check("a coin that already has a trading rule shows as on; the rest are off", row(bot, "BTC")["on"] and row(bot, "BTC")["rule"] == "BTC trend"
      and not any(r["on"] for r in top if r["coin"] != "BTC"))
check("the rule used for new coins defaults to the rule that is trading", bot.status["coin_rule"] == bot.S["strategies"][0]["id"])
n0 = feed.calls
for _ in range(5):
    bot.step()
check("the list is read from the exchange once, then every 10 minutes at most", feed.calls == n0)

r = bot.command("coin_on", {"symbol": sym("ETH")})
new = bot.S["strategies"][-1]
check("turning a coin on copies the rule to that coin and starts it trading", r["ok"] and (new["symbol"], new["kind"], new["trade"], new["enabled"], new["name"])
      == (sym("ETH"), "ema_trend", True, True, "ETH trend") and new["id"] != bot.S["strategies"][0]["id"] and row(bot, "ETH")["on"], r["msg"])
check("the copy keeps the rule's speed, size and long/short setting", all(new[k] == bot.S["strategies"][0][k] for k in ("timeframe", "fast", "slow", "leverage", "long_only", "size_mode")))
r = bot.command("coin_on", {"symbol": sym("ETH")})
check("a coin that is on cannot be turned on twice", r["ok"] is False and "already on" in r["msg"] and len([s for s in bot.S["strategies"] if s["symbol"] == sym("ETH")]) == 1)
r = bot.command("coin_on", {"symbol": sym("LTC")})
check("only coins on the list can be turned on from it", r["ok"] is False and "not in the top-volume list" in r["msg"])
r = bot.command("coin_on", {"symbol": "'; drop/USDT:USDT"})
check("anything else is refused", r["ok"] is False and len(bot.S["strategies"]) == 2)

# another rule as the one coins get
bot.command("strategy_add", {"fields": {"kind": "breakout", "timeframe": "5m", "breakout_entry": 12, "breakout_exit": 6, "long_only": False, "name": "Fast breakout BTC",
                                        "leverage": 0.3}})
fast = bot.S["strategies"][-1]
r = bot.command("coin_rule", {"id": fast["id"]})
check("the rule for new coins can be changed to any rule", r["ok"] and bot.status["coin_rule"] == fast["id"] and "Fast breakout BTC" in r["msg"])
check("an unknown rule is refused", bot.command("coin_rule", {"id": "nope"})["ok"] is False and bot.status["coin_rule"] == fast["id"])
r = bot.command("coin_on", {"symbol": sym("SOL")})
sol = bot.S["strategies"][-1]
check("the next coin turned on gets that rule: 5-minute breakout, long and short, trading", r["ok"] and (sol["symbol"], sol["kind"], sol["timeframe"], sol["long_only"], sol["trade"])
      == (sym("SOL"), "breakout", "5m", False, True) and sol["name"] == "Fast breakout SOL", str(sol["name"]))
check("coins already on keep the rule they have", [s["kind"] for s in bot.S["strategies"] if s["symbol"] == sym("ETH")] == ["ema_trend"])

# off without a position
r = bot.command("coin_off", {"symbol": sym("SOL")})
check("turning a coin off stops its rule trading; the rule stays and keeps scoring", r["ok"] and sol["id"] in [s["id"] for s in bot.S["strategies"]]
      and [s["trade"] for s in bot.S["strategies"] if s["id"] == sol["id"]] == [False] and not row(bot, "SOL")["on"], r["msg"])
check("a coin that is off cannot be turned off", bot.command("coin_off", {"symbol": sym("SOL")})["ok"] is False)
r = bot.command("coin_on", {"symbol": sym("SOL")})
check("turning it on again reuses the rule it already has instead of making another copy", r["ok"] and len([s for s in bot.S["strategies"] if s["symbol"] == sym("SOL")]) == 1
      and row(bot, "SOL")["on"])
bot.command("coin_off", {"symbol": sym("SOL")})

# positions: the trend turns long on BTC and ETH
while feed.i < 46:
    feed.i += 1
    bot.step()
held = {p.symbol for p in ex.snapshot().positions}
check("the coins that are on trade by themselves", held == {sym("BTC"), sym("ETH")}, str(held))
e = row(bot, "ETH")
check("the list shows the open position of a coin", e["side"] == "long" and e["notional"] > 250 and row(bot, "XRP")["side"] is None, str(e))
r = bot.command("coin_off", {"symbol": sym("ETH")})
bot.step()
check("off with a position open: the coin is off and the position stays open", r["ok"] and "no new trades" in r["msg"] and "stays" in r["msg"]
      and sym("ETH") in {p.symbol for p in ex.snapshot().positions} and not row(bot, "ETH")["on"], r["msg"])
check("the list still shows that coin's open position while it is off", row(bot, "ETH")["side"] == "long" and row(bot, "ETH")["notional"] > 250)
r = bot.command("close", {"symbol": sym("ETH"), "side": "long"})
check("its position can be closed by itself from the Overview", r["ok"] and {p.symbol for p in ex.snapshot().positions} == {sym("BTC")}, r["msg"])
for _ in range(3):
    feed.i += 1
    bot.step()
check("a coin that is off is not re-entered while its signal is still long", {p.symbol for p in ex.snapshot().positions} == {sym("BTC")})

# a coin that is on stays listed when it leaves the top 10
bot.command("coin_on", {"symbol": sym("PEPE")})
feed.vol["PEPE"], feed.vol["AVAX"] = 1.0, 5e12
feed.i += 1                                           # a day later: the list is refreshed
bot.step()
names = [r["coin"] for r in bot.status["top"]]
p = row(bot, "PEPE")
check("the list follows the volumes: a new leader appears", names[0] == "AVAX" and "PEPE" not in names[:10])
check("a coin that is on stays listed after it drops out, so it can still be turned off", p["on"] and p.get("outside") and bot.command("coin_off", {"symbol": sym("PEPE"), "close": True})["ok"])

# the exchange not answering
feed.fail = True
feed.i += 1
bot.step()
check("if the exchange does not answer, the last list stays", [r["coin"] for r in bot.status["top"]][0] == "AVAX" and bot.status["equity"] > 0)
feed.fail = False

# dry run: buttons work, nothing is closed
bot, ex, feed = make(mode="dry_run")
bot.step()
r = bot.command("coin_on", {"symbol": sym("ETH")})
check("dry run: a coin can be turned on and only reports", r["ok"] and "read-only mode" in r["msg"] and row(bot, "ETH")["on"])
r = bot.command("coin_off", {"symbol": sym("ETH")})
check("dry run: turning it off sends nothing", r["ok"] and not row(bot, "ETH")["on"])

# no rules at all
bot, ex, feed = make()
bot.step()
for s in list(bot.S["strategies"]):
    bot.command("strategy_delete", {"id": s["id"]})
r = bot.command("coin_on", {"symbol": sym("ETH")})
check("with no rule at all, turning a coin on explains what is missing", r["ok"] is False and "add a strategy first" in r["msg"])

sys.exit(0 if ok else 1)
