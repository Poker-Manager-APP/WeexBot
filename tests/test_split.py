"""Orders over WEEX's max order size on 1000PEPE (10,000,000) go out in parts; other pairs are not split. Uses the same
stand-in for WEEX's servers as test_weex_calls.py. Run:  python tests/test_split.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_weex_calls.py")).read().split('SYM = "BTC/USDT:USDT"')[0]
PEPE_C = ('{"symbol": "1000PEPEUSDT", "baseAsset": "1000PEPE", "quoteAsset": "USDT", "marginAsset": "USDT", "contractType": "PERPETUAL", '
          '"pricePrecision": "7", "quantityPrecision": "-2", "contractVal": "100", "forwardContractFlag": True, "minLeverage": "1", "maxLeverage": "200", '
          '"minOrderSize": "100", "maxOrderSize": "10000000", "maxPositionSize": "50000000", "marketOpenLimitSize": "10000000"},\n    ')
src = src.replace('CONTRACTS = {"symbols": [\n    ', 'CONTRACTS = {"symbols": [\n    ' + PEPE_C, 1)
exec(compile(src, os.path.join(HERE, "test_weex_calls.py"), "exec"))          # x (fake WEEX), ex (WeexExchange), calls, check, last
from tb.exchange import Position  # noqa: E402
from tb import exchange as exmod  # noqa: E402

PEPE, DOGE = "1000PEPE/USDT:USDT", "DOGE/USDT:USDT"
seq, refuse = [9100], {"at": None}
inner = x.fetch


def fetch(url, method="GET", headers=None, body=None):
    if method == "POST" and url.split("?")[0].endswith("/capi/v3/order"):
        inner(url, method, headers, body)                         # recorded in `calls`
        seq[0] += 1
        if refuse["at"] is not None and seq[0] - 9100 == refuse["at"]:
            raise ccxt.InvalidOrder('weex {"code":-1140,"msg":"the order quantity exceeds the max"}')
        return {"orderId": str(seq[0]), "clientOrderId": "c", "success": True, "errorCode": "", "errorMessage": ""}
    return inner(url, method, headers, body)


x.fetch = fetch
orders = lambda: [c for c in calls if c["path"] == "/capi/v3/order" and c["method"] == "POST"]

check("1000PEPE is the pair that is split; WEEX's max for one order there is 10,000,000", exmod.SPLIT_SYMBOLS == {PEPE} and ex._cap(PEPE, "limit") == 10_000_000
      and ex._step(PEPE) == 100, f"{ex._cap(PEPE, 'limit')} {ex._step(PEPE)}")
parts = ex._parts(PEPE, 17_740_600.0, "limit")
check("17,740,600 goes out as 2 parts of 8,870,300, each under the max and on the 100 step", parts == [8_870_300.0, 8_870_300.0], str(parts))
check("an order under the max is one order", ex._parts(PEPE, 9_000_000.0, "limit") == [9_000_000.0])
p = Position(PEPE, "long", 177_406.0, 100.0, 63_863.0, 6_386.0, 10.0, 0.0, 0.0036, 0.0035994)
n0 = len(orders())
r = ex.set_take_profit(p, 0.0036263)
sent = orders()[n0:]
check("the TP for the whole 17,740,600 position: two close orders (SELL / LONG, limit) at the TP price",
      len(sent) == 2 and all(c["fields"].get("side") == "SELL" and c["fields"].get("positionSide") == "LONG" and c["fields"].get("type") == "LIMIT"
                             and float(c["fields"].get("price")) == 0.0036263 for c in sent)
      and sum(float(c["fields"]["quantity"]) for c in sent) == 17_740_600.0, str([c["fields"] for c in sent]))
check("and the bot gets both order ids back", r["ids"] == [str(seq[0] - 1), str(seq[0])] and r["parts"] == 2, str(r))
n0 = len(orders())
ex.reduce_position(p, p.contracts)
sent = orders()[n0:]
check("closing it all at market: two market orders", len(sent) == 2 and all(c["fields"].get("type") == "MARKET" for c in sent)
      and sum(float(c["fields"]["quantity"]) for c in sent) == 17_740_600.0, str([c["fields"] for c in sent]))
n0 = len(orders())
ex.place_order(PEPE, "long", 0.0036 * 25_000_000, "limit", 0.0036, reduce=False)
check("a 25,000,000 limit order to open: three parts", len(orders()) - n0 == 3)
n0 = len(orders())
ex.place_order(DOGE, "long", 0.0932 * 25_000_000, "limit", 0.0932, reduce=False)
check("another pair is not split (as asked: 1000PEPE only)", len(orders()) - n0 == 1)
n0 = len(orders())
refuse["at"] = seq[0] - 9100 + 2                                       # the second part is refused
try:
    ex.set_take_profit(p, 0.0036263)
    check("a refused part is reported", False)
except ccxt.InvalidOrder as e:
    dels = [c for c in calls if c["path"] == "/capi/v3/order" and c["method"] == "DELETE"]
    check("a refused part: the part placed before it is cancelled, and the error says so", "part 2 refused" in str(e) and "cancelled" in str(e) and dels, str(e))
refuse["at"] = None

# the ladder keeps every part as its own
src2 = open(os.path.join(HERE, "test_hand_orders.py")).read().split("# ---- 1. the practice exchange")[0]
g = {"__file__": os.path.join(HERE, "test_hand_orders.py")}
exec(compile(src2, os.path.join(HERE, "test_hand_orders.py"), "exec"), g)
bot, pex, feed, alerts, sig = g["make"]([{**g["LADDER"], "dca_one": True}], votes=(6, 0), start=10000.0)
real_tp = pex.set_take_profit
pex.set_take_profit = lambda pos, price: {**(real_tp(pos, price) or {}), "ids": ["tp|" + pos.symbol + "|" + pos.side, "tp-part-2"]}
g["step"](bot, feed, 60000.0)
g["step"](bot, feed)
lad = next(v["lad"] for v in bot.st["strat"].values() if v.get("lad"))
check("a TP sent in parts: the ladder keeps every part as its own TP", lad["tp_ids"] == ["tp|BTC/USDT:USDT|long", "tp-part-2"] and "tp-part-2" in lad["ids"], str(lad.get("tp_ids")))

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
