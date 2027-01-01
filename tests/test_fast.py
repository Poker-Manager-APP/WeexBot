"""Reacting sooner: the fill watcher, looking again right after a candle closes or a position changes, price alerts, chart candles.
Run:  python tests/test_fast.py"""
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tb import app as appmod, core, vault
from tb.app import App, next_check
from tb.exchange import FillWatch, PaperExchange, PriceFeed

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


BTC, ETH = "BTC/USDT:USDT", "ETH/USDT:USDT"
B = 1_800_000_000                                     # a 5-minute boundary

# ---- 1. when the next check comes
check("normally after the check interval", next_check(B + 100, 5) == B + 105)
check("sooner when a candle closes first", B + 300 + 2 <= next_check(B + 298, 30) <= B + 300 + 3, str(next_check(B + 298, 30) - B))
check("right after a close: still before the next interval", next_check(B + 300.5, 30) < B + 304)
check("once that candle is read: back to the interval", next_check(B + 302.4, 30) == B + 332.4)


# ---- 2. the fill watcher
class Client:
    def __init__(self):
        self.rows, self.n, self.fail, self.last_response_headers = [], 0, None, {}

    def fetch_positions(self):
        self.n += 1
        if self.fail:
            raise self.fail
        return [dict(r) for r in self.rows]


c, woke, can = Client(), [], {"on": False}
w = FillWatch(lambda: c, lambda: can["on"], lambda: woke.append(1), clock=lambda: 0.0)
w.once()
check("nothing that could fill: no requests", c.n == 0)
can["on"] = True
c.rows = [{"symbol": BTC, "side": "long", "contracts": 1.0}]
check("about once a second while something could", abs(w.once() - 1.0) < 1e-9 and c.n == 1 and not woke)
w.once()
check("nothing changed: the bot is left alone", not woke)
c.rows[0]["contracts"] = 2.0
w.once()
check("a fill wakes the bot", len(woke) == 1)
w.once()
check("once", len(woke) == 1)
c.rows = []
w.once()
check("a closed position wakes it too", len(woke) == 2)
c.fail = ConnectionError("down")
a, b = w.once(), w.once()
check("errors: it backs off and says why", b > a >= 2 and "down" in w.err)


class RateLimitExceeded(Exception):
    pass


c.fail = RateLimitExceeded("429")
check("told it asks too much: at least 15 seconds off", w.once() >= 15)
c.fail, c.rows = None, [{"symbol": BTC, "side": "long", "contracts": 5.0}]
w.once()
check("after an outage the first look is only a look", len(woke) == 2 and w.err is None)
c.last_response_headers = {"X-USED-WEIGHT-10S": "450"}
check("most of the allowance used: it makes room", w.once() == 10.0)

# ---- 3. the bot itself
clk = {"t": B + 10.0, "px": 100.0, "slope": 0.001, "lag": False}


class Feed:
    def last_price(self, sym):
        return clk["px"] if sym == BTC else 50.0

    def closed_candles(self, sym, tf, limit=300):
        step = {"5m": 300, "15m": 900, "1h": 3600}[tf]
        last = int(clk["t"] // step) * step - (step if clk["lag"] and clk["t"] % 300 < 8 else 0)
        return [((last - (limit - k) * step) * 1000, 100.0 * (1 + clk["slope"] * (k - limit) * step / 900), 5.0) for k in range(limit)]

    def contract_size(self, sym):
        return 0.001

    def has_symbol(self, sym):
        return sym in (BTC, ETH)


sent = []


def bot_(**s):
    cfg = core.validate(core.merge(core.DEFAULTS, {"mode": "paper", "account": {"base_stake_usdt": 1000.0}, "guard": {"max_account_leverage": 10.0, "max_position_leverage": 10.0}, "strategies": [
        {"name": "L", "kind": "signal_ladder", "symbol": BTC, **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"], "fixed_pct": True, "tp_pct": 0.01, "dca_pct": 0.01, "dca_candle": False,
         "risk_pct": 0.2, "trade": True, "enabled": True, **s}]}))
    return core.Bot(cfg, PaperExchange(Feed(), start_usdt=1000.0), None, notify=lambda *x: sent.append(x), clock=lambda: clk["t"])


b = bot_()
b.step()
clk["t"] += 5
b.step()
tp = b.ex.s["positions"][f"{BTC}|long"]["tp"] if f"{BTC}|long" in b.ex.s["positions"] else list(b.ex.s["positions"].values())[0]["tp"]
clk["t"] += 5
clk["px"] = 98.9                                       # the first DCA order fills
b.step()
p = list(b.ex.s["positions"].values())[0]
check("the TP moves at the very next check after a DCA fill, not up to 30 seconds later", p["tp"] < tp and abs(p["tp"] - p["entry"] * 1.01) < 1e-6, str((tp, p)))

clk.update(t=B + 290.0, px=100.0, slope=0.0)
b = bot_()
b.step()
s = b._ss(b.S["strategies"][0])
at = s["checked"]
clk["t"] = B + 295.0
b.step()
check("waiting for a signal: no second look within the same candle", s["checked"] == at)
clk.update(t=B + 302.5, slope=0.001)
b.step()
check("a new candle: it looks at once, 12 seconds after the last look", s["checked"] == clk["t"] and s.get("lad"), str(s.get("checked")))
clk.update(t=B + 590.0, slope=0.0)
b = bot_()
b.step()
clk.update(t=B + 602.5, lag=True, slope=0.001)
s = b._ss(b.S["strategies"][0])
b.step()
check("WEEX does not list the new candle yet: it asks again at the next check", s.get("again") is True)
clk["t"] = B + 608.5
s["lad"], s["last_exit"], b.st["exits"] = None, None, {}
b.step()
check("and reads it then", s["checked"] == clk["t"] and not s.get("again"))
clk["lag"] = False

# ---- 4. price alerts
clk.update(t=B + 1000.0, px=100.0, slope=0.0)
b = bot_(trade=False)
b.step()


def cmd(name, **a):
    return b.command(name, a)


r = cmd("palert_add", kind="price", symbol=BTC, value=105)
check("a price alert is set, with its direction worked out", r["ok"] and "rises to 105" in r["msg"] and b.st["palerts"][0]["up"], str(r))
check("the same one twice is refused", not cmd("palert_add", kind="price", symbol=BTC, value=105)["ok"])
check("one below the price falls", "falls to 95" in cmd("palert_add", kind="price", symbol=BTC, value="95")["msg"])
for bad in ({"kind": "price", "symbol": "NOPE/USDT:USDT", "value": 1}, {"kind": "price", "symbol": BTC, "value": "abc"}, {"kind": "price", "symbol": BTC, "value": -1}, {"kind": "price", "symbol": BTC, "value": 100},
            {"kind": "x", "symbol": BTC, "value": 1}, {"kind": "pnl", "symbol": BTC, "side": "long", "value": 5}, {"kind": "price", "symbol": BTC, "value": float("nan")}):
    check(f"refused: {bad}", not cmd("palert_add", **bad)["ok"])
sent.clear()
clk.update(t=clk["t"] + 5, px=104.9)
b.step()
check("not before it is reached", not [x for x in sent if x[0] == "alert"])
clk.update(t=clk["t"] + 5, px=105.2)
b.step()
got = [x for x in sent if x[0] == "alert"]
check("reached: one message, with order buttons", len(got) == 1 and "rose to 105" in got[0][1] and got[0][2][0][0] == "Open long", str(got))
clk["t"] += 5
b.step()
check("and then it is gone", len([x for x in sent if x[0] == "alert"]) == 1 and len(b.st["palerts"]) == 1)
now = {"t": clk["t"]}
feed = PriceFeed({"BTCUSDT": BTC}, client=object(), clock=lambda: now["t"])
for dt, px in ((1, 104.0), (2, 94.5), (3, 104.5)):     # a spike between two checks
    feed.ticks.append((clk["t"] + dt, {BTC: px}))
b.ex.price_since = feed.since
clk.update(t=clk["t"] + 5, px=104.5)
b.step()
got = [x for x in sent if x[0] == "alert"]
check("a spike between two checks counts", len(got) == 2 and "fell to 95" in got[1][1] and "104.5" in got[1][1], str(got[1:]))
del b.ex.price_since
clk["px"] = 100.0
cmd("order", symbol=BTC, side="long", type="market", margin=100, leverage=5)
check("a PNL alert on a position", cmd("palert_add", kind="pnl", symbol=BTC, side="long", value=20)["ok"] and cmd("palert_add", kind="pnl", symbol="", side="", value="-50")["ok"])
cmd("advisor_on")
sent.clear()
clk.update(t=clk["t"] + 5, px=105.0)
b.step()
got = [x for x in sent if x[0] == "alert"]
check("it comes with Advisor on as well", len(got) == 1 and "rose to +2" in got[0][1], str(got))
cmd("bot_off")
clk.update(t=clk["t"] + 5, px=89.0)
b.step()
check("and with the bot off", len([x for x in sent if x[0] == "alert"]) == 2, str(sent))
cmd("palert_add", kind="pnl", symbol=BTC, side="long", value=500)
cmd("close", symbol=BTC, side="long")
clk["t"] += 5
b.step()
clk["t"] += 130
b.step()
check("the position is closed: its alert is removed", not b.st["palerts"], str(b.st["palerts"]))
cmd("palert_add", kind="price", symbol=ETH, value=60)
check("the app gets the list, and an alert can be removed", b.step()["palerts"][0]["symbol"] == ETH and cmd("palert_del", id=b.st["palerts"][0]["id"])["ok"] and not b.st["palerts"])

# ---- 5. the program: a tap or a fill does not wait for the next check


class AppFeed(Feed):
    def __init__(self, exchange="weex"):
        pass

    def last_price(self, sym):
        return 100.0

    def closed_candles(self, sym, tf, limit=300):
        step = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}.get(tf, 3600)
        last = int(time.time() // step) * step
        return [((last - (limit - k) * step) * 1000, 100.0, 5.0) for k in range(limit)]

    def candles(self, sym, tf, limit):
        asked.append((sym, tf, limit))
        return [[k, 1.0, 2.0, 0.5, 1.5, 9.0] for k in range(limit)]


asked = []
app = App(tempfile.mkdtemp(), os.path.join(ROOT, "config.example.toml"), env={}, sealer=vault.Plain(), make_paper_feed=AppFeed, start_market=lambda k: None)
with open(os.path.join(app.home, "local.json"), "w") as f:
    f.write('{"poll_seconds": 60}')
threading.Thread(target=app.run, daemon=True).start()
for _ in range(200):
    if app.bot and app.bot.status:
        break
    time.sleep(0.05)
time.sleep(1.0)
t = time.perf_counter()
r = app.submit("palert_add", {"kind": "price", "symbol": BTC, "value": 120})
took = time.perf_counter() - t
check("a command runs at once", r["ok"] and took < 0.3, f"{took:.2f} s {r}")
time.sleep(1.2)
was = app.bot.status["time"]
app.bot.nudge = True
app.bot.poke.set()
time.sleep(0.4)
check("a fill brings the next check forward from 60 seconds to now", app.bot.status["time"] > was)
n = app.bot.status["time"]
time.sleep(1.0)
check("without one it keeps its pace", app.bot.status["time"] == n or time.time() % 300 < 6)
r = app.candles(BTC, "15m")
check("candles for the chart", len(r["rows"]) == 150 and r["secs"] == 900)
app.candles(BTC, "15m")
check("asked once within a few seconds", len(asked) == 1)
for bad in ((BTC, "2m"), ("../x", "15m"), ("NOPE/USDT:USDT", "15m")):
    try:
        app.candles(*bad)
        check(f"refused: {bad}", False)
    except ValueError:
        check(f"refused: {bad}", True)


class Used:                                            # the live prices, reporting how much of WEEX's allowance is used
    def __init__(self, used, age=1.0):
        self.seq, self._age = list(used), age

    def age(self):
        return self._age

    @property
    def used(self):
        return self.seq.pop(0) if len(self.seq) > 1 else self.seq[0]


naps = []
app.price_feed = Used([420, 420, 180])
app._make_room(naps.append)
check("past candles wait while the allowance is mostly used", len(naps) == 2, str(naps))
naps.clear()
app.price_feed = Used([180])
app._make_room(naps.append)
check("and not otherwise", not naps)
app.price_feed = Used([450])
app._make_room(naps.append)
check("never for longer than 20 seconds a page", len(naps) == 20)
app.price_feed = Used([450], age=60)
naps.clear()
app._make_room(naps.append)
check("an old figure holds nothing up", not naps)
app.price_feed = None
app.quit.set()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
