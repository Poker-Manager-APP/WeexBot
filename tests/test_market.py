"""The cross-exchange market picture, against canned Coinalyze answers in the shapes its documentation gives.
Run:  python tests/test_market.py"""
import io
import json
import os
import sys
import urllib.error
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import market

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


NOW = [1_800_000_000.0]
calls, fail = [], {"code": None}
EXCH = [{"name": "Binance", "code": "A"}, {"name": "Coinbase", "code": "C"}, {"name": "Bybit", "code": "6"}, {"name": "OKX", "code": "3"},
        {"name": "Kraken", "code": "K"}, {"name": "Tiny", "code": "Z"}]
SPOT = [{"symbol": "BTCUSDC.A", "exchange": "A", "base_asset": "BTC", "quote_asset": "USDC", "has_buy_sell_data": True},
        {"symbol": "BTCUSDT.A", "exchange": "A", "base_asset": "BTC", "quote_asset": "USDT", "has_buy_sell_data": True},
        {"symbol": "BTCUSD.C", "exchange": "C", "base_asset": "BTC", "quote_asset": "USD", "has_buy_sell_data": True},
        {"symbol": "BTCUSD.K", "exchange": "K", "base_asset": "BTC", "quote_asset": "USD", "has_buy_sell_data": False},
        {"symbol": "BTCUSDT.Z", "exchange": "Z", "base_asset": "BTC", "quote_asset": "USDT", "has_buy_sell_data": True},
        {"symbol": "BTCEUR.C", "exchange": "C", "base_asset": "BTC", "quote_asset": "EUR", "has_buy_sell_data": True},
        {"symbol": "ETHUSDT.A", "exchange": "A", "base_asset": "ETH", "quote_asset": "USDT", "has_buy_sell_data": True},
        {"symbol": "PEPEUSDT.A", "exchange": "A", "base_asset": "PEPE", "quote_asset": "USDT", "has_buy_sell_data": True},
        {"symbol": "1000SATSUSDT.A", "exchange": "A", "base_asset": "1000SATS", "quote_asset": "USDT", "has_buy_sell_data": True},
        {"symbol": "SATSUSDT.A", "exchange": "A", "base_asset": "SATS", "quote_asset": "USDT", "has_buy_sell_data": True},
        {"symbol": "SHIBUSDT.A", "exchange": "A", "base_asset": "SHIB", "quote_asset": "USDT", "has_buy_sell_data": True}]
FUT = [{"symbol": "BTCUSDT_PERP.A", "exchange": "A", "base_asset": "BTC", "quote_asset": "USDT", "is_perpetual": True, "has_buy_sell_data": True, "has_long_short_ratio_data": True},
       {"symbol": "BTCUSDT_PERP.6", "exchange": "6", "base_asset": "BTC", "quote_asset": "USDT", "is_perpetual": True, "has_buy_sell_data": True, "has_long_short_ratio_data": False},
       {"symbol": "BTCUSDT_PERP.3", "exchange": "3", "base_asset": "BTC", "quote_asset": "USDT", "is_perpetual": True, "has_buy_sell_data": True, "has_long_short_ratio_data": True},
       {"symbol": "BTCUSDT_MAR.A", "exchange": "A", "base_asset": "BTC", "quote_asset": "USDT", "is_perpetual": False, "has_buy_sell_data": True, "has_long_short_ratio_data": False},
       {"symbol": "ETHUSDT_PERP.A", "exchange": "A", "base_asset": "ETH", "quote_asset": "USDT", "is_perpetual": True, "has_buy_sell_data": True, "has_long_short_ratio_data": True},
       {"symbol": "1000PEPEUSDT_PERP.A", "exchange": "A", "base_asset": "1000PEPE", "quote_asset": "USDT", "is_perpetual": True, "has_buy_sell_data": True, "has_long_short_ratio_data": True},
       {"symbol": "SHIBUSDT_PERP.3", "exchange": "3", "base_asset": "SHIB", "quote_asset": "USDT", "is_perpetual": True, "has_buy_sell_data": True, "has_long_short_ratio_data": False}]


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener(req, timeout=0):
    u = urlparse(req.full_url)
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    path = u.path.replace("/v1", "")
    syms = q.get("symbols", "").split(",") if q.get("symbols") else []
    calls.append({"path": path, "symbols": syms, "q": q, "key": req.headers.get("Api_key")})
    if fail["code"]:
        raise urllib.error.HTTPError(req.full_url, fail["code"], "x", {"Retry-After": "20"}, None)
    now = int(NOW[0])
    if path == "/exchanges":
        out = EXCH
    elif path == "/spot-markets":
        out = SPOT
    elif path == "/future-markets":
        out = FUT
    elif path == "/ohlcv-history":
        out = []
        for s in syms:
            px = 60030.0 if "_PERP" in s else 60000.0
            if "PEPE" in s:                         # the contract is quoted per 1,000 coins, the spot market per coin
                px = 3.2032 if "_PERP" in s else 0.0032
            bars = [{"t": now - k * 300, "o": px, "h": px, "l": px, "c": px, "v": 100.0, "bv": 60.0 if k < 12 else 50.0, "tx": 9, "btx": 5} for k in range(299, -1, -1)]
            out.append({"symbol": s, "history": bars})
    elif path == "/open-interest-history":
        out = [{"symbol": s, "history": [{"t": now - k * 3600, "o": 1e9, "h": 1e9, "l": 1e9, "c": 1.1e9 if k == 0 else 1.0e9} for k in range(26, -1, -1)]} for s in syms]
    elif path == "/liquidation-history":
        out = [{"symbol": s, "history": [{"t": now - k * 3600, "l": 1e6, "s": 2e6} for k in range(26, -1, -1)]} for s in syms]
    elif path == "/funding-rate":
        out = [{"symbol": s, "value": 0.01 * (i + 1), "update": now * 1000} for i, s in enumerate(syms)]
    elif path == "/long-short-ratio-history":
        out = [{"symbol": s, "history": [{"t": now - 3600, "r": 1.4, "l": 58, "s": 42}, {"t": now, "r": 1.5, "l": 60, "s": 40}]} for s in syms]
    else:
        raise AssertionError(path)
    return Resp(json.dumps(out).encode())


def make(budget=36, coins=("BTC",)):
    calls.clear()
    m = market.Market(market.Coinalyze("KEY123", opener=opener, clock=lambda: NOW[0], budget=budget), clock=lambda: NOW[0])
    m.set_coins(coins)
    return m


def cost():
    return sum(max(1, len(c["symbols"])) for c in calls)


m = make()
m.refresh()
cat = m.catalog["BTC"]
check("markets chosen: spot on Binance (USDT, not USDC) and Coinbase; venues without buy/sell data, small venues and EUR pairs left out",
      [(v, x["symbol"]) for v, x in cat["spot"].items()] == [("Binance", "BTCUSDT.A"), ("Coinbase", "BTCUSD.C")], str(cat["spot"]))
check("markets chosen: perpetuals on Binance, Bybit and OKX; the dated future left out",
      [x["symbol"] for x in cat["perp"].values()] == ["BTCUSDT_PERP.A", "BTCUSDT_PERP.6", "BTCUSDT_PERP.3"], str(cat["perp"]))
check("every request carries the key in the api_key header", all(c["key"] == "KEY123" for c in calls))
p = m.picture("BTC")
check("spot buy share: 60% over the last hour and 15 minutes, lower over 4 h and 24 h",
      p and abs(p["spot"]["buy_pct"]["1h"] - 0.6) < 0.01 and abs(p["spot"]["buy_pct"]["15m"] - 0.6) < 1e-9
      and 0.52 < p["spot"]["buy_pct"]["4h"] < 0.535 and 0.50 < p["spot"]["buy_pct"]["24h"] < 0.51, str(p and p["spot"]))
check("perp buy share is reported separately, with the perp's premium over spot", p["perp"]["venues"] == ["Binance", "Bybit", "OKX"]
      and abs(p["perp"]["buy_pct"]["1h"] - 0.6) < 0.01 and abs(p["perp"]["premium"] - 0.0005) < 1e-9 and p["price"] == 60000.0)
check("open interest: summed in dollars across venues, +10% over 1 h and 24 h", abs(p["perp"]["oi_usd"] - 3.3e9) < 1 and abs(p["perp"]["oi_chg"]["1h"] - 0.1) < 1e-9
      and abs(p["perp"]["oi_chg"]["24h"] - 0.1) < 1e-9, str(p["perp"]["oi_chg"]))
check("liquidations: longs and shorts in dollars, last two hourly bars and last 24 h", p["perp"]["liq_usd"]["2h"] == {"long": 6e6, "short": 12e6}
      and p["perp"]["liq_usd"]["24h"] == {"long": 75e6, "short": 150e6}, str(p["perp"]["liq_usd"]))
check("funding averaged across venues; long/short ratio from the venues that publish it", abs(p["perp"]["funding"] - 0.02) < 1e-9 and p["perp"]["long_short"] == 1.5
      and [c["symbols"] for c in calls if c["path"] == "/long-short-ratio-history"] == [["BTCUSDT_PERP.A", "BTCUSDT_PERP.3"]])
q = [c["q"] for c in calls if c["path"] == "/ohlcv-history"][0]
check("history requests ask for 5-minute bars over the last 25 hours in UNIX seconds", q["interval"] == "5min" and int(q["to"]) == int(NOW[0]) and int(q["to"]) - int(q["from"]) == 90000)
check("first pass used 19 calls (each symbol counts as one), inside the free allowance of 40 a minute", cost() == 19, str(cost()))
n = cost()
NOW[0] += 30
m.refresh()
check("nothing is fetched again before it is due", cost() == n)
NOW[0] += 31
m.refresh()
check("after a minute only the flow numbers are refreshed (5 calls)", cost() == n + 5, str(cost() - n))
NOW[0] += 240
m.refresh()
check("after five minutes the slower numbers are refreshed too", cost() == n + 5 + 5 + 11, str(cost() - n))
check("status reports ok", m.status()["note"] == "ok" and "BTC" in m.status()["coins"])

# a tight allowance: work is spread over passes instead of failing
m = make(budget=12)
m.refresh()
p = m.picture("BTC")
check("tight allowance: the flow numbers arrive first, the slower ones wait", p is not None and "oi_usd" not in p["perp"] and cost() == 8 and "waiting" in m.status()["note"], str(cost()))
NOW[0] += 61
m.refresh()
check("tight allowance: next minute the waiting numbers are fetched", m.picture("BTC")["perp"].get("oi_usd") is not None)

# two coins
m = make(coins=("BTC", "ETH", "NOSUCH"))
m.refresh()
check("two coins in one pass; a coin Coinalyze does not list is named in the status", m.picture("ETH") is not None and m.picture("ETH")["spot"]["venues"] == ["Binance"]
      and "NOSUCH" in m.status()["note"] and cost() <= 36, m.status()["note"])

# failures
m = make()
m.refresh()
fail["code"] = 429
NOW[0] += 61
m.refresh()
check("a 429 answer makes it wait the time the server asks for", m.api.room() == 0 and "waiting" in m.status()["note"])
n = cost()
NOW[0] += 10
m.refresh()
check("no calls are sent during that wait", cost() == n)
fail["code"] = None
NOW[0] += 15
m.refresh()
check("and it resumes afterwards", cost() > n and m.status()["note"].startswith("ok"))
check("the last good picture stays usable for 10 minutes", m.picture("BTC") is not None)
fail["code"] = 401
NOW[0] += 700
m.refresh()
check("a refused key is reported plainly, and a picture older than 10 minutes is no longer used", "refused the API key" in m.status()["note"] and m.picture("BTC") is None, m.status()["note"])
fail["code"] = None
# a futures contract quoted per 1,000 coins (1000PEPE) takes its spot numbers from the coin itself (PEPE)
m = make(coins=("1000PEPE", "1000SATS", "1000SHIB", "1000NOPE"))
m.refresh()
pic = m.picture("1000PEPE")
check("1000PEPE: the buy-pressure numbers come from PEPE's spot market", pic is not None and pic["spot"]["venues"] == ["Binance"] and abs(pic["spot"]["buy_pct"]["15m"] - 0.6) < 1e-9
      and m.catalog["1000PEPE"]["alias"] == "PEPE", str(pic and pic["spot"]))
check("1000PEPE: its futures numbers stay those of the 1000PEPE contract", list(m.catalog["1000PEPE"]["perp"].values())[0]["symbol"] == "1000PEPEUSDT_PERP.A")
check("1000PEPE: the price and the premium are per 1,000 coins, not a thousandfold off", abs(pic["price"] - 3.2) < 1e-9 and abs(pic["perp"]["premium"] - 0.001) < 1e-9,
      f"{pic['price']} {pic['perp']['premium']}")
check("a coin whose own name starts with 1000 and has its own spot market is left as it is", "alias" not in m.catalog["1000SATS"]
      and list(m.catalog["1000SATS"]["spot"].values())[0]["symbol"] == "1000SATSUSDT.A")
pic = m.picture("1000SHIB")
check("1000SHIB with no contract of that name in the feed: SHIB's spot and futures markets stand in, prices as they are",
      pic is not None and m.catalog["1000SHIB"]["mult"] == 1.0 and abs(pic["spot"]["buy_pct"]["15m"] - 0.6) < 1e-9 and abs(pic["perp"]["premium"] - 0.0005) < 1e-9, str(pic and pic["perp"]))
check("a name that matches nothing stays without data, and the note says so", m.picture("1000NOPE") is None and "1000NOPE" in m.status()["note"], m.status()["note"])
check("no key: the feed stays off", market.start("") is None)
check("coin name from a market symbol", market.coin_of("eth/USDT:USDT") == "ETH")

sys.exit(0 if ok else 1)
