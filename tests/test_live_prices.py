"""Live prices: one request for every pair on its own thread, shared with the bot; the app's small live answer; the pace of
requests; all open orders in one request; and how long a check takes. Nothing touches the network.
Run:  python tests/test_live_prices.py"""
import copy
import gzip
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_weex_calls.py")).read().split('SYM = "BTC/USDT:USDT"')[0]
exec(compile(src, os.path.join(HERE, "test_weex_calls.py"), "exec"))          # x (stand-in WEEX), ex, calls, RESP, check, NOW
from tb import app as appmod, core, exchange as E  # noqa: E402

BTC, ETH, DOGE = "BTC/USDT:USDT", "ETH/USDT:USDT", "DOGE/USDT:USDT"
T24, OPEN, ALGO = ("GET", "/capi/v3/market/ticker/24hr"), ("GET", "/capi/v3/openOrders"), ("GET", "/capi/v3/openAlgoOrders")
n_of = lambda key: sum(1 for c in calls if (c["method"], c["path"]) == key)

# ---- 1. the pace of requests
c = E._weex_client()
cost = c.api["contract"]["get"]["capi/v3/market/ticker/24hr"]["cost"]
per10 = lambda ms: 10_000 / ms / (cost / 40)                          # weight per 10 seconds when requests go out back to back (that ticker weighs 40)
feed_w = 40 * 10 / E.PriceFeed.FAST
check("the bot's connection, a backtest and the live prices together stay within WEEX's 500 weight per 10 seconds",
      c.enableRateLimit and c.rateLimit == E.PACE and per10(E.PACE) + per10(E.PACE_BACKTEST) + feed_w <= 500, f"{per10(E.PACE)} {per10(E.PACE_BACKTEST)} {feed_w}")

# ---- 2. the price feed
t = [1000.0]
RESP[T24] = [{"symbol": "BTCUSDT", "lastPrice": "60050", "markPrice": "60070", "indexPrice": "60040"}, {"symbol": "ETHUSDT", "lastPrice": "2000", "markPrice": "2001", "indexPrice": "2002"},
             {"symbol": "NEWUSDT", "lastPrice": "5"}, {"symbol": "DOGEUSDT", "lastPrice": ""}]
ids = E.feed_ids(x.markets)
check("names are matched to the futures pair, not to the spot market of the same name", ids["BTCUSDT"] == BTC and len([m for m in x.markets.values() if m["id"] == "BTCUSDT"]) == 2)
f = E.PriceFeed(ids, client=x, clock=lambda: t[0])
n0 = n_of(T24)
wait = f.once()
check("one request gives every pair's last price (not the mark or index price)", n_of(T24) == n0 + 1 and f.price(BTC) == 60050.0 and f.price(ETH) == 2000.0 and f.price(DOGE) is None)
check("nobody is looking at the app: read every 4 seconds", abs(wait - 4.0) < 0.01, str(wait))
f.viewed = t[0]
check("the app is open: every 2 seconds", abs(f.once() - 2.0) < 0.01)
t[0] += 7
check("a price older than 6 seconds is not used", f.price(BTC) is None)
x.last_response_headers = {"X-Used-Weight-10s": "430"}
inner, x.fetch = x.fetch, lambda *a, **k: (inner(*a, **k), setattr(x, "last_response_headers", {"X-Used-Weight-10s": "430"}))[0]
check("most of WEEX's allowance is used up: it waits for it to come back", f.once() == 10.0 and f.used == 430)
x.fetch = inner
x.last_response_headers = {}
keep = RESP[T24]
RESP[T24] = ccxt.RateLimitExceeded("weex 429")
check("WEEX says too many requests: a pause of 15 seconds, longer than its 10-second ban", f.once() >= 15 and "RateLimitExceeded" in f.err)
RESP[T24] = ccxt.NetworkError("down")
w = [f.once() for _ in range(8)]
check("no connection: tried again later and later, at most a minute apart", w[0] >= 4 and w[-1] == 60.0 and sorted(w) == w, str(w))
RESP[T24] = []
f.once()
check("an empty answer is an error, and the last good prices are not wiped", "no prices" in f.err and f.tick[BTC] == 60050.0)
RESP[T24] = keep
f.once()
check("back: prices again, the error cleared", f.price(BTC) == 60050.0 and f.err is None and f.fails == 0)

# ---- 3. the bot uses them
ex._quotes().feed = f
ex._quotes().tick_at = 0.0
n0 = n_of(T24)
check("the bot takes the live price without a request of its own", ex.last_price(BTC) == 60050.0 and ex.peek_price(ETH) == 2000.0 and n_of(T24) == n0)
t[0] += 60
check("live prices stopped: the bot asks WEEX itself, as before", ex.last_price(BTC) == 60050.0 and n_of(T24) == n0 + 1)
t[0] -= 60

# ---- 4. what the app is shown
status = {"time": 5.0, "equity": 1030.0, "upnl": 30.0, "prices": {BTC: 60000.0, "OLD/USDT:USDT": 1.0},
          "positions": [{"symbol": BTC, "side": "long", "notional": 1800.0, "mark": 60000.0, "entry": 59000.0, "upnl": 30.0, "margin": 180.0, "x_equity": 1.7, "orders": []},
                        {"symbol": ETH, "side": "short", "notional": 1000.0, "mark": 2000.0, "entry": 2000.0, "upnl": 0.0, "margin": 100.0, "x_equity": 1.0, "orders": []},
                        {"symbol": "OLD/USDT:USDT", "side": "long", "notional": 10.0, "mark": 1.0, "entry": 1.0, "upnl": 0.0, "margin": 1.0, "x_equity": 0.0, "orders": []}],
          "top": [{"symbol": BTC, "last": 60000.0, "change": 0.2, "volume": 1.0}, {"symbol": "OLD/USDT:USDT", "last": None, "change": None}]}
before = copy.deepcopy(status)
f.tick = {BTC: 60500.0, ETH: 2020.0}
v = core.live_view(status, f)
p, q, o = v["positions"]
check("a long: last price, size and PNL move with the price", p["mark"] == 60500.0 and abs(p["upnl"] - 0.03 * 1500) < 1e-9 and abs(p["notional"] - 0.03 * 60500) < 1e-9)
check("a short loses when the price rises", abs(q["upnl"] + 0.5 * 20) < 1e-9 and q["mark"] == 2020.0)
check("a pair with no live price stays as the bot last saw it", o["mark"] == 1.0 and o["upnl"] == 0.0 and v["prices"]["OLD/USDT:USDT"] == 1.0)
check("equity and total PNL move by the same amount", abs(v["upnl"] - (45 - 10)) < 1e-9 and abs(v["equity"] - 1035.0) < 1e-9)
check("the coin list: last price now, and the 24-hour change that goes with it", v["top"][0]["last"] == 60500.0 and abs(v["top"][0]["change"] - 0.21) < 1e-9 and v["top"][1]["last"] is None)
check("the bot's own record is not touched", status == before)
t[0] += 60
check("prices too old: the app shows the bot's last check, as before", core.live_view(status, f) == {} and core.live_view(status, None) == {})
t[0] -= 60


class A(appmod.App):
    def __init__(self):
        self.price_feed, self.fail, self.bot = f, None, type("B", (), {"status": status})()


a = A()
f.viewed = 0.0
L = a.live()
check("the app's 2-second answer is small: prices, PNL, equity, and when the bot last finished a check", L["time"] == 5.0 and L["positions"][0]["mark"] == 60500.0
      and "orders" not in L["positions"][0] and L["equity"] == v["equity"] and L["price_age"] < 1 and f.viewed == t[0])
check("the full status carries the live prices as well", a.status()["positions"][0]["mark"] == 60500.0 and a.status()["time"] == 5.0)

# ---- 5. open orders of every pair in one request, once it has proven to be complete
ex._quotes().feed = None
SYMS = [BTC, ETH, DOGE]
base = RESP[OPEN]


def serve(rows_all):
    def g(url, method="GET", headers=None, body=None):
        r = inner(url, method, headers, body)
        u = calls[-1]
        if (method, u["path"]) in (OPEN, ALGO):
            s = u["fields"].get("symbol")
            if s is None:
                return rows_all[u["path"]]
            return [o for o in r if o["symbol"] == s]
        return r
    return g


good = {OPEN[1]: base, ALGO[1]: RESP[ALGO]}
x.fetch = serve(good)
first = ex.open_orders(SYMS)
check("first read: pair by pair, and the one-request list compared with it", len(first) == 3 and ex._one_read[False]["ok"] and ex._one_read[True]["ok"])
n0, m0 = n_of(OPEN), n_of(ALGO)
again = ex.open_orders(SYMS)
check("from then on 2 requests instead of 6, same orders", n_of(OPEN) == n0 + 1 and n_of(ALGO) == m0 + 1 and again == first, str(len(again)))
check("an order on a pair that was not asked for is left out", all(r["symbol"] in SYMS for r in ex.open_orders(SYMS)) and ex.open_orders([ETH, DOGE, "XAU/USDT:USDT"]) == [])
x.fetch = serve({OPEN[1]: base * 50, ALGO[1]: RESP[ALGO]})
n0 = n_of(OPEN)
got = ex.open_orders(SYMS)
check("a full page could be cut off: read pair by pair instead", len([r for r in got if not r.get("algo")]) == 2 and n_of(OPEN) >= n0 + 4)
ex._one_read = {False: {"ok": False, "retry": 0.0}, True: {"ok": False, "retry": 0.0}}
x.fetch = serve({OPEN[1]: base[:1], ALGO[1]: []})
got = ex.open_orders(SYMS)
check("a one-request list that misses an order is never used", not ex._one_read[False]["ok"] and not ex._one_read[True]["ok"] and len(got) == 3)
x.fetch = inner

# ---- 6. the small answer needs a session; big answers are packed
src2 = open(os.path.join(os.path.dirname(HERE), "tb", "dashboard.py")).read()
check("the live answer is behind the sign-in like the status", src2.index("if not self._authed():\n                return self._signin()") < src2.index('if path == "/api/live"'))

# ---- 7. how long a check took
src3 = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
g = {"__file__": os.path.join(HERE, "test_hand_orders.py")}
exec(compile(src3, os.path.join(HERE, "test_hand_orders.py"), "exec"), g)
bot, pex, feed, alerts, sig = g["make"]([g["LADDER"]], votes=(0, 0))
real = pex.snapshot
pex.snapshot = lambda: (time.sleep(0.05), real())[1]
g["step"](bot, feed, 60000.0)
took = bot.took
check("each check is timed, with where the time went", took["s"] >= 0.05 and took["parts"]["account"] >= 0.05 and abs(sum(took["parts"].values()) - took["s"]) < 0.02
      and bot.report()["took"] == took, str(took))

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
