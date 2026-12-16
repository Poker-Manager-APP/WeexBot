"""Checks every request the bot sends to WEEX, without touching the network.

The real CCXT WEEX connector builds and signs each request; only the final HTTP call is replaced,
so the paths and fields below are exactly what would go over the wire.
Run:  python tests/test_weex_calls.py
"""
import json
import os
import sys
from urllib.parse import urlparse, parse_qs

import ccxt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb.exchange import WeexExchange, LiveFeed, PaperExchange, ReadOnly, EXCHANGES

CONTRACTS = {"symbols": [
    {"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT", "marginAsset": "USDT", "pricePrecision": "1", "quantityPrecision": "4",
     "baseAssetPrecision": "4", "quotePrecision": "8", "contractVal": "0.0001", "delivery": ["00:00:00", "08:00:00", "16:00:00"],
     "forwardContractFlag": True, "minLeverage": "1", "maxLeverage": "400", "buyLimitPriceRatio": "0.01", "sellLimitPriceRatio": "0.01",
     "makerFeeRate": "0.0002", "takerFeeRate": "0.0008", "minOrderSize": "0.0001", "maxOrderSize": "1200", "maxPositionSize": "5000",
     "marketOpenLimitSize": "120"},
    {"symbol": "DOGEUSDT", "baseAsset": "DOGE", "quoteAsset": "USDT", "marginAsset": "USDT", "pricePrecision": "5", "quantityPrecision": "0",
     "baseAssetPrecision": "0", "quotePrecision": "8", "contractVal": "100", "delivery": ["00:00:00", "08:00:00", "16:00:00"],
     "forwardContractFlag": True, "minLeverage": "1", "maxLeverage": "200", "buyLimitPriceRatio": "0.01", "sellLimitPriceRatio": "0.01",
     "makerFeeRate": "0.0002", "takerFeeRate": "0.0008", "minOrderSize": "100", "maxOrderSize": "10000000", "maxPositionSize": "50000000",
     "marketOpenLimitSize": "1000000"},
    {"symbol": "ETHUSDT", "baseAsset": "ETH", "quoteAsset": "USDT", "marginAsset": "USDT", "contractType": "PERPETUAL", "pricePrecision": "2", "quantityPrecision": "3",
     "contractVal": "0.001", "forwardContractFlag": True, "minLeverage": "1", "maxLeverage": "400", "minOrderSize": "0.001", "maxOrderSize": "100000"},
    {"symbol": "XAUUSDT", "baseAsset": "XAU", "quoteAsset": "USDT", "marginAsset": "USDT", "contractType": "TRADIFI_PERPETUAL", "pricePrecision": "2",
     "quantityPrecision": "3", "contractVal": "0.001", "forwardContractFlag": True, "minLeverage": "1", "maxLeverage": "100", "minOrderSize": "0.001", "maxOrderSize": "1000"}]}
SPOT = {"symbols": [{"symbol": "BTCUSDT", "status": "TRADING", "baseAsset": "BTC", "baseAssetPrecision": "8", "quoteAsset": "USDT",
                     "quoteAssetPrecision": "8", "tickSize": "0.1", "stepSize": "0.00001", "minTradeAmount": "0.0001", "maxTradeAmount": "99999",
                     "takerFeeRate": "0.001", "makerFeeRate": "0.001", "enableTrade": True, "enableDisplay": True}]}
NOW = [1_800_000_000_000]
POSITIONS = [{"id": 1, "asset": "USDT", "symbol": "BTCUSDT", "side": "LONG", "marginType": "ISOLATED", "separatedMode": "COMBINED",
              "leverage": "3.00", "size": "0.0300", "openValue": "1800.000", "openFee": "0.99", "fundingFee": "0", "marginSize": "600",
              "isolatedMargin": "600", "createdTime": 1, "updatedTime": 2, "unrealizePnl": "30.0", "liquidatePrice": "40500"}]
RESP = {
    ("GET", "/api/v3/exchangeInfo"): SPOT,
    ("GET", "/capi/v3/market/exchangeInfo"): CONTRACTS,
    ("GET", "/api/v3/coins"): [],
    ("GET", "/capi/v3/account/balance"): [{"asset": "USDT", "balance": "1500.5", "availableBalance": "900.25", "frozen": "0", "unrealizePnl": "30"}],
    ("GET", "/capi/v3/account/position/allPosition"): POSITIONS,
    ("POST", "/capi/v3/order"): {"orderId": "9001", "clientOrderId": "c", "success": True, "errorCode": "", "errorMessage": ""},
    ("POST", "/capi/v3/account/leverage"): {"code": "200", "msg": "success", "requestTime": 1},
    ("POST", "/capi/v3/account/marginType"): {"code": "200", "msg": "success", "requestTime": 1},
    ("DELETE", "/capi/v3/allOpenOrders"): [],
    ("POST", "/capi/v3/algoOrder"): {"algoId": "8101", "clientAlgoId": "c", "success": True, "errorCode": "", "errorMessage": ""},
    ("DELETE", "/capi/v3/order"): {"orderId": "7002", "success": True, "errorCode": "", "errorMessage": ""},
    ("DELETE", "/capi/v3/algoOrder"): {"algoId": "8001", "success": True, "errorCode": "", "errorMessage": ""},
    ("GET", "/capi/v3/openOrders"): [      # WEEX's documented shape: a resting reduce-only sell (the target) and a resting buy (a re-entry)
        {"avgPrice": "0", "clientOrderId": "a", "cumQuote": "0", "executedQty": "0", "orderId": 7001, "origQty": "0.03", "price": "60360.0", "reduceOnly": True,
         "side": "SELL", "positionSide": "LONG", "status": "NEW", "stopPrice": "0", "symbol": "BTCUSDT", "time": 1775758733006, "timeInForce": "GTC", "type": "LIMIT",
         "updateTime": 1775758733006, "workingType": "UNKNOWN_PRICE_TYPE"},
        {"avgPrice": "0", "clientOrderId": "b", "cumQuote": "0", "executedQty": "0.001", "orderId": 7002, "origQty": "0.0066", "price": "59640.0", "reduceOnly": False,
         "side": "BUY", "positionSide": "LONG", "status": "PARTIALLY_FILLED", "stopPrice": "0", "symbol": "BTCUSDT", "time": 1775758733006, "timeInForce": "GTC", "type": "LIMIT",
         "updateTime": 1775758733006, "workingType": "UNKNOWN_PRICE_TYPE"}],
    ("GET", "/capi/v3/openAlgoOrders"): [
        {"algoId": 8001, "clientAlgoId": "c", "algoType": "CONDITIONAL", "orderType": "STOP_MARKET", "symbol": "BTCUSDT", "side": "SELL", "positionSide": "LONG",
         "timeInForce": "IOC", "quantity": "0.03", "algoStatus": "UNTRIGGERED", "actualOrderId": 0, "actualPrice": "0.00000", "triggerPrice": "45000.0", "price": "0.00000",
         "tpTriggerPrice": None, "tpPrice": None, "slTriggerPrice": None, "slPrice": None, "tpOrderType": None, "workingType": "CONTRACT_PRICE", "closePosition": False,
         "reduceOnly": True, "createTime": 1775732228695, "updateTime": 1775732228695, "triggerTime": 0}],
    ("DELETE", "/capi/v3/algoOpenOrders"): [],
    ("GET", "/capi/v3/market/ticker/24hr"): [
        {"symbol": "DOGEUSDT", "priceChangePercent": "0.021", "lastPrice": "0.0932", "volume": "5000000000", "quoteVolume": "466000000", "markPrice": "0.0932", "indexPrice": "0.0932"},
        {"symbol": "XAUUSDT", "priceChangePercent": "0.001", "lastPrice": "4100", "volume": "900000", "quoteVolume": "3690000000", "markPrice": "4100", "indexPrice": "4100"},
        {"symbol": "BTCUSDT", "priceChangePercent": "-0.0125", "lastPrice": "60050", "volume": "40000", "quoteVolume": "2402000000", "markPrice": "60050", "indexPrice": "60040"},
        {"symbol": "ETHUSDT", "priceChangePercent": "0.004", "lastPrice": "2081.8", "volume": "623160", "quoteVolume": "1310647345.19", "markPrice": "2081.8", "indexPrice": "2082.7"}],
    ("GET", "/capi/v3/market/premiumIndex"): [{"symbol": "BTCUSDT", "markPrice": "60001", "indexPrice": "60000", "forecastFundingRate": "0.00006",
                                               "lastFundingRate": "0.00011", "interestRate": "0.001", "nextFundingTime": NOW[0] + 1000,
                                               "time": NOW[0], "collectCycle": 480}],
}
calls = []


def fake_fetch(url, method="GET", headers=None, body=None):
    u = urlparse(url)
    fields = {k: v[0] for k, v in parse_qs(u.query).items()}
    if body:
        fields.update(json.loads(body))
    h = headers or {}
    calls.append({"method": method, "path": u.path, "host": u.netloc, "fields": fields, "signed": bool(h.get("ACCESS-SIGN")),
                  "key": h.get("ACCESS-KEY"), "passphrase": h.get("ACCESS-PASSPHRASE")})
    if u.path == "/capi/v3/market/klines":
        step = 86_400_000 if fields.get("interval") == "1d" else 60_000
        n = int(fields.get("limit", 5))
        start = (NOW[0] // step) * step - (n - 1) * step            # last row is the still-forming candle
        return [[start + i * step, "60000", "61000", "59000", str(60000 + i), "10", start + (i + 1) * step - 1, "600000", 5, "5", "300000"] for i in range(n)]
    r = RESP[(method, u.path)]
    if isinstance(r, Exception):                                      # what ccxt raises when WEEX answers with an error
        raise r
    return r


x = ccxt.weex({"apiKey": "KEY", "secret": "SECRET", "password": "PASSPHRASE", "enableRateLimit": False, "options": {"defaultType": "swap"}})
x.fetch = fake_fetch
x.milliseconds = lambda: NOW[0]
ex = WeexExchange(read_only=False, client=x)
ex.load()

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


def last(path, method=None):
    return [c for c in calls if c["path"] == path and (method is None or c["method"] == method)][-1]


SYM = "BTC/USDT:USDT"
m = x.markets[SYM]
check("markets loaded: the BTC perpetual, with WEEX's smallest quantity as the step", m["swap"] and m["precision"]["amount"] == 0.0001 and m["id"] == "BTCUSDT", str(m["precision"]))
check("the exchange list knows WEEX: three keys, your VIP 3 fees, no money moves", EXCHANGES["weex"]["keys"] == ("weex_key", "weex_secret", "weex_passphrase")
      and EXCHANGES["weex"]["fees"] == {"taker": 0.00055, "maker": 0.00018} and EXCHANGES["weex"]["can_bank"] is False and ex.CAN_BANK is False)

snap = ex.snapshot()
p = snap.positions[0]
px = ex.last_price(SYM)
check("snapshot: wallet, unrealised P&L and equity", (snap.wallet, snap.available, snap.upnl, snap.equity) == (1500.5, 900.25, 30.0, 1530.5), str(snap))
check("snapshot: 0.03 BTC is reported as 300 contracts of 0.0001 BTC", (p.symbol, p.side, p.contracts, p.contract_size) == (SYM, "long", 300.0, 0.0001), str(p))
check("snapshot: position value at the current price, entry, margin and leverage", abs(p.notional - 0.03 * px) < 1e-6 and p.entry == 60000.0
      and p.margin == 600.0 and p.leverage == 3.0 and p.mark == px, str(p))
b = last("/capi/v3/account/balance")
check("balance and positions requests are signed with key and passphrase, on the futures host",
      b["signed"] and b["key"] == "KEY" and b["passphrase"] == "PASSPHRASE" and b["host"] == "api-contract.weex.com"
      and last("/capi/v3/account/position/allPosition")["signed"])
ex.wallet_includes_upnl = True
check("the 'wallet already includes open profit' switch is honoured", ex.snapshot().equity == 1500.5)
ex.wallet_includes_upnl = False

c = ex.closed_candles(SYM, "1d", 50)
check("candles: the still-forming candle is dropped", len(c) == 49 and c[-1][0] + 86_400_000 <= NOW[0], f"{len(c)}")
check("candles request and volume", last("/capi/v3/market/klines")["fields"].get("symbol") == "BTCUSDT" and len(c[0]) == 3 and c[0][2] == 10.0)

ex.open_position(SYM, "long", 2250.0)
f = last("/capi/v3/order")["fields"]
want = int(2250.0 / (px * 0.0001)) * 0.0001
check("open long: BUY / LONG market order, quantity in BTC rounded down to the step",
      (f["symbol"], f["side"], f["positionSide"], f["type"]) == ("BTCUSDT", "BUY", "LONG", "MARKET") and abs(float(f["quantity"]) - want) < 1e-9
      and float(f["quantity"]) * px <= 2250.0, str(f))
check("the order is signed and goes to the live order endpoint", last("/capi/v3/order")["signed"] and last("/capi/v3/order")["method"] == "POST")
check("a plain open carries no stop and is not reduce-only", "slTriggerPrice" not in f and not f.get("reduceOnly"), str(f))
ex.open_position(SYM, "short", 2250.0)
f = last("/capi/v3/order")["fields"]
check("open short: SELL / SHORT", (f["side"], f["positionSide"]) == ("SELL", "SHORT"), str(f))
ex.open_position(SYM, "long", 2250.0, 0.25)
f = last("/capi/v3/order")["fields"]
check("open long with an outage stop: the order carries a stop 25% under the price", f["side"] == "BUY" and abs(float(f["slTriggerPrice"]) / px - 0.75) < 1e-4, str(f))
ex.open_position(SYM, "short", 2250.0, 0.25)
f = last("/capi/v3/order")["fields"]
check("open short with an outage stop: the stop sits 25% above", f["side"] == "SELL" and abs(float(f["slTriggerPrice"]) / px - 1.25) < 1e-4, str(f))
try:
    ex.open_position(SYM, "long", 3.0)
    small = False
except ValueError:
    small = True
check("an order smaller than one step is refused before anything is sent", small)

ex.set_take_profit(p, 61234.56)
f = last("/capi/v3/order")["fields"]
check("TP order: a limit close long (SELL / LONG) for the whole position at the TP price, sent like the WEEX app: no reduce-only flag",
      (f["side"], f["positionSide"], f["type"], f["timeInForce"]) == ("SELL", "LONG", "LIMIT", "GTC") and "reduceOnly" not in f
      and abs(float(f["quantity"]) - 0.03) < 1e-12 and abs(float(f["price"]) - 61234.5) < 0.11, str(f))
ex.place_limit(SYM, "long", 400.0, 59800.04)
f = last("/capi/v3/order")["fields"]
check("ladder re-entry: a resting limit BUY / LONG that adds to the position, whole steps, not reduce-only",
      (f["side"], f["positionSide"], f["type"], f["timeInForce"]) == ("BUY", "LONG", "LIMIT", "GTC") and not f.get("reduceOnly")
      and abs(float(f["quantity"]) - 0.0066) < 1e-12 and abs(float(f["price"]) - 59800.0) < 0.11 and "slTriggerPrice" not in f, str(f))
ex.place_limit(SYM, "short", 400.0, 60500.0)
f = last("/capi/v3/order")["fields"]
check("ladder re-entry on a short: a resting limit SELL / SHORT above the price",
      (f["side"], f["positionSide"], f["type"]) == ("SELL", "SHORT", "LIMIT") and not f.get("reduceOnly") and abs(float(f["quantity"]) - 0.0066) < 1e-12, str(f))
try:
    ex.place_limit(SYM, "long", 3.0, 59800.0)
    small = False
except ValueError:
    small = True
check("a re-entry smaller than one step is refused before anything is sent", small)
n0 = len(calls)
check("smallest order: WEEX's quantity step (0.0001 BTC) at the price asked, with no request sent", abs(ex.min_usdt(SYM, 60000.0) - max(0.0001, float(m["limits"]["amount"]["min"] or 0)) * 60000.0) < 1e-9
      and ex.min_usdt(SYM, 60000.0) >= 6.0 and len(calls) == n0, str(ex.min_usdt(SYM, 60000.0)))
rows = ex.open_orders([SYM])
tg, add, stop = (rows + [None] * 3)[:3]
check("open orders: read from WEEX's two lists for that market, signed, nothing written", [c["path"] for c in calls[n0:]] == ["/capi/v3/openOrders", "/capi/v3/openAlgoOrders"]
      and all(c["method"] == "GET" and c["signed"] and c["fields"].get("symbol") == "BTCUSDT" for c in calls[n0:]), str(calls[n0:]))
check("open orders: the target is a reduce-only limit sell for 0.03 BTC at its price", len(rows) == 3 and (tg["side"], tg["price"], tg["trigger"], tg["reduce"]) == ("sell", 60360.0, None, True)
      and abs(tg["qty"] - 0.03) < 1e-12 and abs(tg["usdt"] - 0.03 * 60360.0) < 1e-6, str(rows))
check("open orders: a part-filled re-entry shows what is still waiting", (add["side"], add["price"], add["reduce"]) == ("buy", 59640.0, False) and abs(add["qty"] - 0.0056) < 1e-12, str(add))
check("open orders: the stop comes from WEEX's separate stop list, with its trigger price", (stop["side"], stop["price"], stop["trigger"], stop["reduce"]) == ("sell", None, 45000.0, True), str(stop))
check("open orders can be read by the dry-run adapter too", len(WeexExchange(read_only=True, client=x).open_orders([SYM])) == 3)
ex.reduce_position(p, 127.9)
f = last("/capi/v3/order")["fields"]
check("reduce a long: a market close long (SELL / LONG, no reduce-only flag), whole steps, never more than held",
      (f["side"], f["positionSide"], f["type"]) == ("SELL", "LONG", "MARKET") and "reduceOnly" not in f and abs(float(f["quantity"]) - 0.0127) < 1e-12, str(f))
ex.reduce_position(p, 99999)
check("reduce is capped at the position size", abs(float(last("/capi/v3/order")["fields"]["quantity"]) - 0.03) < 1e-12)

# ---- a short is closed the same way: BUY / SHORT, no reduce-only flag; a close order WEEX lists back counts as one
from tb.exchange import Position, _order_rows                                   # noqa: E402
sp = Position(SYM, "short", 1384.0, 0.0001, 1384 * 0.0001 * 43300.0, 600.0, 10.0, 0.0, 43300.0, 43300.0)
ex.set_take_profit(sp, 43210.0)
f = last("/capi/v3/order")["fields"]
check("TP on a short: a limit close short (BUY / SHORT) for 0.1384 BTC at 43,210, no reduce-only flag",
      (f["side"], f["positionSide"], f["type"]) == ("BUY", "SHORT", "LIMIT") and "reduceOnly" not in f and f["quantity"] == "0.1384" and float(f["price"]) == 43210.0, str(f))
ex.reduce_position(sp, 1384)
f = last("/capi/v3/order")["fields"]
check("market close of a short: BUY / SHORT market, no reduce-only flag", (f["side"], f["positionSide"], f["type"]) == ("BUY", "SHORT", "MARKET") and "reduceOnly" not in f, str(f))
r = _order_rows([{"symbol": SYM, "side": "buy", "price": 43210.0, "amount": 0.1384, "remaining": 0.1384, "id": "1", "info": {"positionSide": "SHORT"}},
                 {"symbol": SYM, "side": "sell", "price": 43800.0, "amount": 0.05, "remaining": 0.05, "id": "2", "info": {"positionSide": "SHORT"}}], lambda q: 1.0)
check("read back: a BUY / SHORT order is a close (the TP), a SELL / SHORT order adds (a DCA order)", [x["reduce"] for x in r] == [True, False], str(r))
keep = RESP[("POST", "/capi/v3/order")]
RESP[("POST", "/capi/v3/order")] = {"success": False, "errorCode": "-1140", "errorMessage": "Parameter validation failed."}
try:
    ex.set_take_profit(sp, 43210.0)
    msg = ""
except Exception as e:
    msg = str(e)
RESP[("POST", "/capi/v3/order")] = keep
check("a refused close names what was sent, so the cause can be found", "close short = BUY / SHORT LIMIT 0.1384 @ 43210" in msg, msg[:300])

# ---- orders placed by hand from the app
ex.place_order(SYM, "long", 600.0)
f = last("/capi/v3/order")["fields"]
check("hand order, market long: BUY / LONG market, whole steps, never over the amount asked",
      (f["side"], f["positionSide"], f["type"]) == ("BUY", "LONG", "MARKET") and not f.get("reduceOnly") and abs(float(f["quantity"]) - 0.0099) < 1e-12
      and float(f["quantity"]) * px <= 600.0 and "timeInForce" not in f and "price" not in f, str(f))
ex.place_order(SYM, "short", 600.0)
f = last("/capi/v3/order")["fields"]
check("hand order, market short: SELL / SHORT", (f["side"], f["positionSide"], f["type"]) == ("SELL", "SHORT", "MARKET") and not f.get("reduceOnly"), str(f))
ex.place_order(SYM, "long", 600.0, "limit", price=59000.04)
f = last("/capi/v3/order")["fields"]
check("hand order, limit long: a resting GTC limit at the price typed, sized from that price",
      (f["side"], f["positionSide"], f["type"], f["timeInForce"]) == ("BUY", "LONG", "LIMIT", "GTC") and abs(float(f["price"]) - 59000.0) < 0.11
      and abs(float(f["quantity"]) - 0.0101) < 1e-12, str(f))
for tif in ("IOC", "FOK"):
    ex.place_order(SYM, "long", 600.0, "limit", price=59000.0, tif=tif)
    f = last("/capi/v3/order")["fields"]
    check(f"hand order, limit with {tif}: the time in force goes out as chosen", f["type"] == "LIMIT" and f["timeInForce"] == tif, str(f))
ex.place_order(SYM, "short", 600.0, "limit", price=61000.0, tp=58000.0, sl=63000.0)
f = last("/capi/v3/order")["fields"]
check("hand order with take-profit and stop: both travel on the same order as trigger prices",
      (f["side"], f["positionSide"]) == ("SELL", "SHORT") and float(f["tpTriggerPrice"]) == 58000.0 and float(f["slTriggerPrice"]) == 63000.0 and not f.get("reduceOnly"), str(f))
ex.place_order(SYM, "long", 600.0, "limit", price=62000.0, reduce=True, max_contracts=300)
f = last("/capi/v3/order")["fields"]
check("hand close with a limit: a close long (SELL / LONG, no reduce-only flag), resting at its price",
      (f["side"], f["positionSide"], f["type"], f["timeInForce"]) == ("SELL", "LONG", "LIMIT", "GTC") and "reduceOnly" not in f and float(f["price"]) == 62000.0, str(f))
ex.place_order(SYM, "long", 99999.0, reduce=True, max_contracts=300)
f = last("/capi/v3/order")["fields"]
check("hand close at the market: a close long, never more than the position holds",
      (f["side"], f["positionSide"], f["type"]) == ("SELL", "LONG", "MARKET") and "reduceOnly" not in f and abs(float(f["quantity"]) - 0.03) < 1e-12, str(f))
n_plain = len([c for c in calls if c["path"] == "/capi/v3/order" and c["method"] == "POST"])
ex.place_order(SYM, "long", 600.0, "trigger", trigger=61000.0, tp=64000.0, sl=59500.0)
a = last("/capi/v3/algoOrder", "POST")
f = a["fields"]
check("hand trigger order: goes to WEEX's conditional-order endpoint, signed, as a market order that waits for its trigger price",
      a["signed"] and (f["side"], f["positionSide"], f["type"]) == ("BUY", "LONG", "STOP_MARKET") and float(f["triggerPrice"]) == 61000.0
      and abs(float(f["quantity"]) - 0.0098) < 1e-12 and "timeInForce" not in f
      and len([c for c in calls if c["path"] == "/capi/v3/order" and c["method"] == "POST"]) == n_plain, str(f))
check("its take-profit and stop ride along as preset prices", float(f["presetTakeProfitPrice"]) == 64000.0 and float(f["presetStopLossPrice"]) == 59500.0, str(f))
n0 = len(calls)
for bad, why in ((lambda: ex.place_order(SYM, "long", 600.0, "limit", price=59000.0, post_only=True), "post-only (WEEX has none here)"),
                 (lambda: ex.place_order(SYM, "long", 3.0), "an order under one step"),
                 (lambda: WeexExchange(read_only=True, client=x).place_order(SYM, "long", 600.0), "any order in dry run")):
    try:
        bad()
        refused = False
    except (ValueError, ReadOnly):
        refused = True
    check(f"refused before anything is sent: {why}", refused and not [c for c in calls[n0:] if c["method"] != "GET"], str(calls[n0:]))
ex.cancel_order(SYM, "7002")
c = last("/capi/v3/order", "DELETE")
check("cancel one order: a signed DELETE for that order id only", c["signed"] and c["fields"].get("orderId") == "7002", str(c))
ex.cancel_order(SYM, "8001", algo=True)
c = last("/capi/v3/algoOrder", "DELETE")
check("cancel one trigger or stop order: a signed DELETE on the conditional-order endpoint", c["signed"] and "8001" in c["fields"].values(), str(c))
rows = ex.open_orders([SYM])
check("open orders carry the id each can be cancelled by, and mark the conditional ones",
      [r["id"] for r in rows] == ["7001", "7002", "8001"] and [bool(r.get("algo")) for r in rows] == [False, False, True], str(rows))
n0 = len(calls)
check("price for the order form: read from the 24-hour list the bot already keeps, with no extra request", ex.peek_price(SYM) == 60050.0 and len(calls) == n0, str(calls[n0:]))

ex.prepare_symbol(SYM, 3)
lv, mt = last("/capi/v3/account/leverage")["fields"], last("/capi/v3/account/marginType")["fields"]
check("leverage and isolated margin are set on the symbol, for both directions",
      (lv["symbol"], lv["marginType"], float(lv["isolatedLongLeverage"]), float(lv["isolatedShortLeverage"])) == ("BTCUSDT", "ISOLATED", 3.0, 3.0)
      and mt["marginType"] == "ISOLATED", str(lv) + str(mt))
check("isolated margin is asked for in COMBINED mode (one position per side)", mt.get("separatedType") == "COMBINED", str(mt))
keep = RESP[("POST", "/capi/v3/account/marginType")]
RESP[("POST", "/capi/v3/account/marginType")] = ccxt.BadRequest('weex {"code":-1140,"msg":"Parameter validation failed."}')
n_mt = len([c for c in calls if c["path"] == "/capi/v3/account/marginType"])
ex.prepare_symbol(SYM, 3)
tried = [c["fields"] for c in calls if c["path"] == "/capi/v3/account/marginType"][n_mt:]
check("if WEEX does not take the combined setting, isolated alone is asked for, and the leverage is still set",
      len(tried) == 2 and tried[0].get("separatedType") == "COMBINED" and "separatedType" not in tried[1] and last("/capi/v3/account/leverage") is not None, str(tried))
RESP[("POST", "/capi/v3/account/marginType")] = keep

from tb.exchange import _merge, Position as _P                                  # noqa: E402
m = _merge([_P(SYM, "short", 1000.0, 0.0001, 4330.0, 433.0, 10.0, -5.0, 43300.0, 43200.0),
            _P(SYM, "short", 384.0, 0.0001, 1662.7, 166.3, 10.0, 2.0, 43300.0, 43500.0),
            _P(SYM, "long", 10.0, 0.0001, 43.3, 4.3, 10.0, 0.0, 43300.0, 43000.0)])
s0 = [p for p in m if p.side == "short"][0]
check("separated positions on one side are read as one: whole size, margin, P&L and the weighted entry price",
      len(m) == 2 and s0.contracts == 1384.0 and abs(s0.margin - 599.3) < 1e-9 and s0.upnl == -3.0 and abs(s0.entry - (1000 * 43200 + 384 * 43500) / 1384) < 1e-9, str(m))

n_algo = len([c for c in calls if c["path"] == "/capi/v3/algoOpenOrders"])
ex.cancel_all_orders([SYM], keep_stops=True)
check("replacing a sale order: resting orders go, stop orders stay",
      last("/capi/v3/allOpenOrders")["method"] == "DELETE" and last("/capi/v3/allOpenOrders")["fields"]["symbol"] == "BTCUSDT"
      and len([c for c in calls if c["path"] == "/capi/v3/algoOpenOrders"]) == n_algo)
ex.cancel_all_orders([SYM])
check("closing a position: resting orders and stop orders are both cancelled",
      len([c for c in calls if c["path"] == "/capi/v3/algoOpenOrders"]) == n_algo + 1 and last("/capi/v3/algoOpenOrders")["fields"]["symbol"] == "BTCUSDT")
RESP[("GET", "/capi/v3/account/position/allPosition")] = []
check("with nothing open the snapshot is flat", ex.snapshot().positions == [] and ex.snapshot().equity == 1500.5)
RESP[("GET", "/capi/v3/account/position/allPosition")] = POSITIONS

check("market lookup used by the control app: futures only", ex.has_symbol(SYM) and not ex.has_symbol("BTC/USDT") and not ex.has_symbol("NOPE/USDT:USDT"))
check("funding rate read for the AI packet", ex.funding_rate(SYM) == 0.00011, str(ex.funding_rate(SYM)))

top = ex.top_markets(10)
check("top coins by 24-hour volume: WEEX futures only, biggest first, gold and stock contracts left out",
      [r["coin"] for r in top] == ["BTC", "ETH", "DOGE"] and top[0] == {"symbol": SYM, "coin": "BTC", "volume": 2402000000.0, "last": 60050.0, "change": -0.0125}
      and last("/capi/v3/market/ticker/24hr")["host"] == "api-contract.weex.com" and not last("/capi/v3/market/ticker/24hr")["signed"], str(top))
check("the list can be cut to any length", [r["coin"] for r in ex.top_markets(2)] == ["BTC", "ETH"])

moved = 0
for fn in (lambda: ex.transfer_to_spot(1), lambda: ex.convert(1, "USDC"), lambda: ex.withdraw("USDC", 1, "addr", "SOL")):
    try:
        fn()
    except NotImplementedError:
        moved += 1
check("money moves are not available on WEEX in this version (the bot pauses and reports instead)", moved == 3 and ex.network_info("USDC", "SOL") is None)

ro = WeexExchange(read_only=True, client=x)
n = len(calls)
blocked = 0
for fn in (lambda: ro.open_position(SYM, "long", 100), lambda: ro.reduce_position(p, 1), lambda: ro.set_take_profit(p, 70000),
           lambda: ro.prepare_symbol(SYM, 3), lambda: ro.cancel_all_orders([SYM]), lambda: ro.place_limit(SYM, "long", 100, 59000)):
    try:
        fn()
    except ReadOnly:
        blocked += 1
check("dry-run adapter refuses all 6 write calls before any request is built", blocked == 6 and len(calls) == n)
check("dry-run adapter still reads", ro.snapshot().equity == 1530.5)
check("no request went anywhere but WEEX's two API hosts", {c["host"] for c in calls} <= {"api-contract.weex.com", "api-spot.weex.com"}, str({c["host"] for c in calls}))

# ---- practice mode on WEEX prices: whole steps, WEEX's name, and no simulated money moves
pub = ccxt.weex({"enableRateLimit": False, "options": {"defaultType": "swap"}})
pub.fetch = fake_fetch
pub.milliseconds = lambda: NOW[0]
n = len(calls)
feed = LiveFeed(client=pub, exchange="weex")
check("public price feed needs no key", all(not c["signed"] for c in calls[n:]) and feed.last_price(SYM) == px)
check("the public feed lists the same top coins, so practice mode shows them too", [r["coin"] for r in feed.top_markets(10)] == ["BTC", "ETH", "DOGE"]
      and PaperExchange(feed, start_usdt=1.0).top_markets(1)[0]["coin"] == "BTC")
check("public feed: one contract is one step; DOGE trades in whole coins", feed.contract_size(SYM) == 0.0001 and feed.contract_size("DOGE/USDT:USDT") == 1.0
      and feed.has_symbol(SYM) and not feed.has_symbol("BTC/USDT"))
paper = PaperExchange(feed, start_usdt=1500.0, fee=0.00055, slip=0.0002, maker=0.00018, name="WEEX", can_bank=False)
paper.prepare_symbol(SYM, 3)
paper.open_position(SYM, "long", 2250.0)
pp = paper.snapshot().positions[0]
check("practice account on WEEX prices: same whole-step sizing as the real adapter", pp.contracts == int(2250.0 / (px * 0.0001)) and pp.contract_size == 0.0001
      and abs(pp.notional - pp.contracts * 0.0001 * px) < 1e-6 and (paper.NAME, paper.CAN_BANK, paper.MAKER) == ("WEEX", False, 0.00018), str(pp))

sys.exit(0 if ok else 1)
