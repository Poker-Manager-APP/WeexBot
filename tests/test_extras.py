"""Daily P&L report, buttons on phone alerts, the app address learned from the tunnel, and the backtest (engine and the
app's background job). Run:  python tests/test_extras.py"""
import math
import os
import random
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
src = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
exec(compile(src, os.path.join(HERE, "test_hand_orders.py"), "exec"))          # make, step, cmd, pos, check, LADDER, BTC
from tb import app as appmod, backtest, core, vault  # noqa: E402
from tb.app import App  # noqa: E402

# ---- 1. daily report
bot, ex, feed, alerts, sig = make([LADDER], votes=(6, 0))
lt = time.localtime(feed.t)
at = time.strftime("%H:%M", time.localtime(feed.t + 600))
bot.cfg["alerts"]["daily_report"] = at
step(bot, feed, 60000.0)
step(bot, feed)
check("before the report time: no report", not [m for k, m in alerts if k == "report"])
sig["votes"] = (0, 0)
step(bot, feed, 61500.0, minutes=5)
step(bot, feed)
step(bot, feed, minutes=10)
rep = [m for k, m in alerts if k == "report"]
check("at the report time: one report, with balance, the closed trade and its result", len(rep) == 1 and "Balance" in rep[0]
      and "Closed: 1 trade(s), 1 won" in rep[0] and "Signal ladder BTC: 1, +" in rep[0], rep[0] if rep else str(alerts[-3:]))
step(bot, feed, minutes=30)
check("only once a day", len([m for k, m in alerts if k == "report"]) == 1)
step(bot, feed, minutes=24 * 60)
rep = [m for k, m in alerts if k == "report"]
check("next day: another, with the change since the last report and no trades", len(rep) == 2 and "since the last report" in rep[1] and "Closed: no trades" in rep[1], rep[-1])
bot, ex, feed, alerts, sig = make([LADDER])
bot.cfg["alerts"]["daily_report"] = time.strftime("%H:%M", time.localtime(feed.t - 3 * 3600))
step(bot, feed)
check("first start long after the time: no report straight away, counting starts now", not [m for k, m in alerts if k == "report"] and bot.st.get("report_eq"))
bot.cfg["alerts"]["daily_report"] = ""
bot.st.pop("report_day")
step(bot, feed)
check("empty = off", not [m for k, m in alerts if k == "report"])

# ---- 2. buttons on phone alerts
sent = []


class Answer:
    def read(self):
        return b"{}"


real = urllib.request.urlopen
urllib.request.urlopen = lambda req, timeout=10: sent.append(req) or Answer()
try:
    appmod.notifier("tradebot-abcdefghijk", "WEEX", "https://bot.example.com")("signal", "BTCUSDT LONG", [("Open long", f"order={BTC}&side=long"), ("Open the app", "")])
    h = {k.lower(): v for k, v in sent[-1].header_items()}
    check("a tap on the alert opens the app", h.get("click") == "https://bot.example.com/")
    check("Open long opens the order form for that pair", h.get("actions") == "view, Open long, https://bot.example.com/#order=BTC%2FUSDT%3AUSDT&side=long; view, Open the app, https://bot.example.com/",
          h.get("actions"))
    appmod.notifier("tradebot-abcdefghijk", "WEEX", "")("signal", "BTCUSDT LONG", [("Open long", "order=x&side=long")])
    h = {k.lower(): v for k, v in sent[-1].header_items()}
    check("without the app's address: the message alone", "actions" not in h and "click" not in h)
    appmod.notifier("tradebot-abcdefghijk", "WEEX", "https://bot.example.com")("error", "x")
    check("an alert with no buttons still opens the app on a tap", {k.lower(): v for k, v in sent[-1].header_items()}.get("click") == "https://bot.example.com/")
finally:
    urllib.request.urlopen = real

# ---- 3. backtest engine
random.seed(5)
t0 = 1_800_000_000_000 - 12 * 86_400_000
m5, px = [], 60000.0
for i in range(12 * 288):
    o = px
    px = 60000.0 * (1 + 0.02 * math.sin(i / 70)) * (1 + random.gauss(0, 0.0006))
    m5.append([t0 + i * 300_000, o, max(o, px) * 1.0004, min(o, px) * 0.9996, px, 5.0])
fees = {"taker": 0.0005, "maker": 0.0002, "slippage": 0.0002}
guard = {**core.DEFAULTS["guard"], "max_account_leverage": 5.0, "max_position_leverage": 5.0}
G = {"name": "Grid BTC", "kind": "grid", "symbol": BTC, **core.KIND_INFO["grid"]["presets"][1]["fields"], "risk_pct": 0.3}
r = backtest.run(G, m5, 1000.0, guard, fees, 0.0001)
check("a grid in a sideways market: round trips and a result after fees", r["days"] == 8.0 and r["grid"]["rounds"] > 5 and r["start"] == 1000.0
      and abs(r["end"] - (1000 + r["pnl"])) < 1e-6, str({k: r[k] for k in ("pnl", "trades", "grid", "max_dd")}))
check("the summary has what the app shows", all(k in r for k in ("max_dd", "fees", "best", "worst", "hold", "curve", "hows", "open")) and len(r["curve"]) > 100)
S = {"name": "Signal ladder BTC", "kind": "signal_ladder", "symbol": BTC, **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"], "risk_pct": 0.1}
r2 = backtest.run(S, m5, 1000.0, guard, fees, 0.0001)
check("the signal ladder runs on the same candles", r2["trades"] >= 1 and r2["trades"] == sum(r2["hows"].values()), str(r2["hows"]))
r3 = backtest.run({**S, "risk_pct": 0.001}, m5, 1000.0, guard, fees, 0.0001, min_usdt=lambda sym, px: 50.0)
check("a strategy that could not trade says why", r3["trades"] == 0 and r3["blocked"] and "min. order size" in r3["blocked"][0][0].lower() and r3["blocked"][0][1] > 0,
      str(r3["blocked"]))
try:
    backtest.run({**S, "kind": "ai"}, m5, 1000.0, guard, fees, 0.0001)
    check("AI decisions cannot be backtested", False)
except ValueError:
    check("AI decisions cannot be backtested", True)
rp = backtest.Replay(BTC, m5, 0.0001)
rp.t = m5[100][0] / 1000 + 30
q = rp.closed_candles(BTC, "15m", 300)
check("the replay hands out only candles that had closed", q and q[-1][0] + 900_000 <= rp.t * 1000 and len(rp.closed_candles(BTC, "1h", 5)) == 5)

# ---- 4. the app: backtest job, address learned from the tunnel, alert settings
home = tempfile.mkdtemp()


class HFeed:
    def __init__(self, exchange="weex"):
        pass

    def closed_candles(self, sym, tf, limit=300):
        return []

    def last_price(self, sym):
        return 60000.0

    def contract_size(self, sym):
        return 0.0001

    def has_symbol(self, sym):
        return True

    def history(self, sym, tf, since, until, progress=None):
        if progress:
            progress(1.0)
        shift = until - 300_000 - m5[-1][0]                    # the same candles, moved to end now
        return [[r[0] + shift] + r[1:] for r in m5 if since <= r[0] + shift < until]


a = App(home, os.path.join(ROOT, "config.example.toml"), env={}, sealer=vault.Plain(), make_paper_feed=HFeed, start_market=lambda k: None)
text = open(os.path.join(home, "config.toml")).read().replace("poll_seconds = 30", "poll_seconds = 1")
open(os.path.join(home, "config.toml"), "w").write(text)
threading.Thread(target=a.run, daemon=True).start()
end = time.time() + 30
while time.time() < end and not (a.bot and a.bot.status):
    time.sleep(0.1)
r = a.bot.submit("strategy_add", {"fields": {"kind": "grid", "name": "Grid BTC", "symbol": BTC, **core.KIND_INFO["grid"]["presets"][1]["fields"]}})
sid = next(x["id"] for x in a.bot.S["strategies"] if x["kind"] == "grid")
msg = a.backtest_start(sid, 7)
end = time.time() + 120
while time.time() < end and a.backtest_status()["running"]:
    time.sleep(0.2)
b = a.backtest_status()
check("the app runs a backtest on a side thread and keeps the result", "started" in msg and not b["running"] and b["result"] and b["result"]["days"] == 7.0
      and not b["error"], str(b.get("error")))
lb = a.bot.submit("strategy_add", {"fields": {"kind": "signal_ladder", "name": "SL ETH", "symbol": "ETH/USDT:USDT", "min_buy_pct": 0.52,
                                               **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"]}})
lid = next(x["id"] for x in a.bot.S["strategies"] if x["kind"] == "signal_ladder")
a.backtest_start(lid, 7, {"fixed_pct": True, "tp_pct": 0.0075, "dca_pct": 0.01})
end = time.time() + 120
while time.time() < end and a.backtest_status()["running"]:
    time.sleep(0.2)
b2 = a.backtest_status()
st = next(x for x in a.bot.S["strategies"] if x["id"] == lid)
check("a what-if run: other settings for this run only, the strategy itself unchanged", b2["result"] and b2["result"]["tested"]["fixed_pct"] is True
      and b2["result"]["tested"]["tp_pct"] == 0.0075 and st["fixed_pct"] is False, str(b2.get("error")))
check("the buy-pressure filter is left out and the result says so", any("buy-pressure" in x for x in b2["result"]["left_out"]) and st["min_buy_pct"] == 0.52)
try:
    a.backtest_start(lid, 7, {"tp_pct": 0.9, "fixed_pct": True})
    check("a what-if with a setting out of range is refused", False)
except ValueError as e:
    check("a what-if with a setting out of range is refused", "0.1% to 20%" in str(e), str(e))
check("it starts from the account's equity now", abs(b["result"]["start"] - a.bot.status["equity"]) < 1e-6, f"{b['result']['start']} {a.bot.status['equity']}")
check("the live bot was not touched by it", not a.bot.st.get("trades") and not [p for p in a.bot.ex.snapshot().positions])
for bad, why in ((7, "already"), (10, "7, 14 or 30")):
    try:
        if bad == 7:
            a._bt["running"] = True
        a.backtest_start(sid, bad)
        check("refused: " + why, False)
    except ValueError as e:
        check("refused: " + why, why in str(e), str(e))
    a._bt["running"] = False
a.learn_url("https://bot.example.com")
check("the tunnel address is learned once for the alert buttons", a.load_cfg()["alerts"]["app_url"] == "https://bot.example.com")
a.learn_url("https://other.example.com")
check("and not overwritten by another address later", a.load_cfg()["alerts"]["app_url"] == "https://bot.example.com")
msg = a.set_app_settings({"daily_report": "7:30"})
check("the daily report time is saved, written as 07:30", a.load_cfg()["alerts"]["daily_report"] == "07:30" and "07:30" in msg and a.bot.cfg["alerts"]["daily_report"] == "07:30")
for v, ok_ in (("25:00", False), ("", True), ("bot.example.com", False)):
    try:
        a.set_app_settings({"daily_report": v} if ":" in v or not v else {"app_url": v})
        check(f"{v or 'empty'} accepted", ok_)
    except ValueError:
        check(f"{v} refused", not ok_)
check("the default report time is 21:00", core.DEFAULTS["alerts"]["daily_report"] == "21:00")
a.quit.set()
a.restart.set()

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
