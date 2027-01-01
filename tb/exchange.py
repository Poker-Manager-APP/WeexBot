"""Exchange adapters. The bot only ever talks to this small interface:

    snapshot()                         -> Snapshot (futures wallet, unrealised P&L, open positions)
    closed_candles(symbol, tf, limit)  -> [(open_time_ms, close, volume), ...] closed candles only, oldest first
    last_price(symbol)                 -> float
    has_symbol(symbol)                 -> bool
    funding_rate(symbol)               -> float or None
    open_position(symbol, side, usdt, stop_pct=0)
                                       -> opens `usdt` of notional at market; stop_pct > 0 attaches an exchange-side
                                          stop that far from the entry, so the position is covered if the bot goes offline
    reduce_position(pos, contracts)    -> market close order
    place_limit(symbol, side, usdt, price)
                                       -> a resting limit order that opens or adds `usdt` of notional at `price`
    set_take_profit(pos, price)        -> a resting limit close order for the whole position (the TP order)
    place_order(symbol, side, usdt, kind, price, trigger, tif, reduce, tp, sl, post_only, max_contracts)
                                       -> one order placed by hand: market, limit or trigger; opens/adds to `side`, or reduces it
    cancel_order(symbol, order_id, algo=False)
                                       -> removes one resting order (algo=True: a trigger/stop order, which WEEX lists apart)
    cancel_all_orders(symbols, keep_stops=False)
                                       -> keep_stops=True removes resting orders only (a sale order being replaced)
    prepare_symbol(symbol, leverage)   -> isolated margin + exchange leverage
    transfer_to_spot(usdt) / spot_free(code) / convert(usdt, coin) / withdraw(code, amount, address, network)
    network_info(code, network)        -> None or {"withdraw": bool, "fee": float, "min": float, "all": [...]}
    top_markets(n)                     -> the n USDT perpetual coins with the most 24-hour volume on this exchange

WeexExchange    real WEEX account through CCXT. WEEX counts a position in the coin itself (0.01 BTC), so this adapter
                counts in "steps" (the smallest quantity WEEX accepts for that market) and reports the step as the
                contract size. The rest of the bot then works in whole contracts.
PaperExchange   simulated account. Prices come from a feed: WEEX's public data in paper mode,
                a scripted series in tests and replays.

EXCHANGES lists the exchange the app runs on (WEEX). WEEX cannot move money out of the futures wallet here
(CAN_BANK = False): at the goal or the floor the bot closes positions, pauses and tells you instead.
"""
from dataclasses import dataclass, asdict
import collections
import math
import threading
import time


@dataclass
class Position:
    symbol: str
    side: str            # "long" | "short"
    contracts: float
    contract_size: float
    notional: float      # USDT
    margin: float        # USDT posted
    leverage: float
    upnl: float
    mark: float
    entry: float


@dataclass
class Snapshot:
    wallet: float
    available: float
    upnl: float
    equity: float
    positions: list


def _pair(symbol):
    """BTC/USDT:USDT -> BTCUSDT, the way exchanges write a pair."""
    return str(symbol or "").split(":")[0].replace("/", "")


class ReadOnly(Exception):
    """Raised when something tries to send an order or move money in dry-run mode."""


# What a hand-placed order can carry on each exchange, as the installed connection supports it. The app offers only these.
ORDER_OPTIONS = {"weex": {"tif": ("GTC", "IOC", "FOK"), "post_only": False, "trigger": True, "tp_sl": True}}


def _order_side(side, reduce):
    """The buy/sell of an order that opens or adds to `side`, or (reduce) closes part of it."""
    return "buy" if (side == "long") != bool(reduce) else "sell"


def _order_params(x, symbol, kind, trigger, tif, reduce, tp, sl, post_only):
    p = {}
    if reduce:
        p["reduceOnly"] = True
    if kind == "trigger":
        p["triggerPrice"] = float(x.price_to_precision(symbol, trigger))
    elif kind == "limit":
        if post_only:
            p["postOnly"] = True
        elif tif and tif != "GTC":
            p["timeInForce"] = tif
    if tp and not reduce:                                     # attached to the entry: both close the position at the market price when reached
        p["takeProfit"] = {"triggerPrice": float(x.price_to_precision(symbol, tp))}
    if sl and not reduce:
        p["stopLoss"] = {"triggerPrice": float(x.price_to_precision(symbol, sl))}
    return p


# ------------------------------------------------------------------ real exchange
def _ipv4_only():
    """WEEX's allow-list for an API key takes IPv4 addresses only. A computer that also has IPv6 would otherwise reach
    WEEX from an address that is not on the list and be refused, so connections made through CCXT stay on IPv4."""
    try:
        import socket
        import urllib3.util.connection as conn
        conn.allowed_gai_family = lambda: socket.AF_INET
    except Exception:
        pass


# WEEX allows 500 weight per 10 seconds from one address. CCXT waits rateLimit milliseconds x a request's cost before sending
# it, and its costs for futures are 5 x WEEX's weight. At CCXT's own 20 ms that is a fifth of what WEEX allows, and the
# all-pairs ticker (weight 40, cost 200) makes the bot stand still for 4 seconds every time. Shares of the 500 used here:
#   the bot's own connection, at most 200 (10 ms) + the live prices, 200 (one read of 40 every 2 s) + a backtest, at most 100 (20 ms)
PACE, PACE_BACKTEST = 10, 20


def _weex_client(api_key="", secret="", passphrase=""):
    import ccxt
    _ipv4_only()
    cfg = {"enableRateLimit": True, "rateLimit": PACE, "options": {"defaultType": "swap"}}
    if api_key:
        cfg.update(apiKey=api_key, secret=secret, password=passphrase)
    return ccxt.weex(cfg)


def lend_markets(src, dst):
    """Gives client `dst` the list of pairs `src` has already read: no second download, and one copy in memory."""
    if getattr(src, "markets", None):
        for k in ("markets", "markets_by_id", "symbols", "ids", "currencies", "currencies_by_id", "codes"):
            if hasattr(src, k):
                setattr(dst, k, getattr(src, k))
    return dst


SPLIT_SYMBOLS = {"1000PEPE/USDT:USDT"}       # pairs whose orders are split under WEEX's max order size (10,000,000 for 1000PEPE)


class WeexExchange:
    NAME, CAN_BANK = "WEEX", False
    ORDER_OPTIONS = ORDER_OPTIONS["weex"]

    def __init__(self, api_key="", secret="", passphrase="", read_only=True, wallet_includes_upnl=False, client=None):
        self.x = client if client is not None else _weex_client(api_key, secret, passphrase)
        self.read_only = read_only
        self.wallet_includes_upnl = wallet_includes_upnl
        self._one_read = {False: {"ok": False, "retry": 0.0}, True: {"ok": False, "retry": 0.0}}      # see _orders_of

    def load(self):
        self.x.load_markets()

    def _guard(self):
        if self.read_only:
            raise ReadOnly("read-only mode: no orders are placed")

    def _step(self, symbol):
        """The smallest quantity WEEX accepts for this market, in the coin (0.0001 BTC). One step = one contract here."""
        return float(self.x.market(symbol)["precision"]["amount"])

    def _qty(self, symbol, contracts):
        return float(self.x.amount_to_precision(symbol, round(contracts * self._step(symbol), 12)))

    def _cap(self, symbol, kind):
        """WEEX's largest quantity for one order on this pair (a market order may have a lower one), for the pairs in
        SPLIT_SYMBOLS. None elsewhere: there every order goes out whole, as before."""
        if symbol not in SPLIT_SYMBOLS:
            return None
        m = self.x.market(symbol)
        info = m.get("info") or {}
        caps = [((m.get("limits") or {}).get("amount") or {}).get("max"), info.get("maxOrderSize")]
        if kind == "market":
            caps.append(info.get("marketOpenLimitSize"))
        vals = []
        for c in caps:
            try:
                if c not in (None, "") and float(c) > 0:
                    vals.append(float(c))
            except (TypeError, ValueError):
                pass
        return min(vals) if vals else 10_000_000.0

    def _parts(self, symbol, qty, kind):
        """`qty` cut into equal parts under the max order size (1% under it), each on the quantity step; the last takes the rest."""
        cap = self._cap(symbol, kind)
        if not cap or qty <= cap * 0.99:
            return [qty]
        step = self._step(symbol)
        n = math.ceil(qty / (cap * 0.99))
        each = math.floor(qty / n / step + 1e-9) * step
        parts = [float(self.x.amount_to_precision(symbol, each))] * (n - 1)
        parts.append(float(self.x.amount_to_precision(symbol, round(qty - sum(parts), 12))))
        return [q for q in parts if q > 0]

    def _send(self, symbol, kind, side, qty, price, params):
        """One order, or several when it is over the max order size. Returns the first answer with every part's id in "ids".
        If a later part is refused, the resting parts already placed are cancelled (market parts have filled) and the
        refusal is raised, saying how many parts went through."""
        parts = self._parts(symbol, qty, kind)
        if len(parts) == 1:
            return self.x.create_order(symbol, kind, side, qty, price, dict(params))
        done = []
        for i, q in enumerate(parts):
            try:
                done.append(self.x.create_order(symbol, kind, side, q, price, dict(params)))
            except Exception as e:
                if kind == "limit":
                    for o in done:
                        try:
                            self.x.cancel_order(str(o.get("id")), symbol)
                        except Exception:
                            pass
                note = (f" [order split in {len(parts)} parts under the max order size; part {i + 1} refused"
                        + (", the parts placed before it were cancelled]" if kind == "limit"
                           else f", {i} part(s) placed before it]" if "triggerPrice" in params else f", {i} part(s) filled before it]"))
                try:
                    e.args = ((str(e.args[0]) if e.args else str(e)) + note,) + tuple(e.args[1:])
                except Exception:
                    pass
                raise
        first = dict(done[0] or {})
        first["ids"] = [str(o.get("id")) for o in done if o and o.get("id")]
        first["parts"] = len(done)
        return first

    # ---- reads
    def snapshot(self):
        bal = self.x.fetch_balance({"type": "swap"})
        u = bal.get("USDT") or {}
        wallet, avail = float(u.get("total") or 0), float(u.get("free") or 0)
        out, marks, self.separated = [], {}, set()
        for p in self.x.fetch_positions():
            size = float(p.get("contracts") or 0)              # WEEX reports the size in the coin
            if size <= 0:
                continue
            sym = p["symbol"]
            if str((p.get("info") or {}).get("separatedMode") or "").upper() == "SEPARATED":
                self.separated.add(sym)
            if sym not in marks:
                marks[sym] = self.last_price(sym)              # WEEX does not send a mark price with the position
            mark, step = marks[sym], self._step(sym)
            notional, lev = size * mark, float(p.get("leverage") or 0)
            margin = float(p.get("initialMargin") or 0) or (notional / lev if lev else 0.0)
            out.append(Position(sym, p.get("side") or "long", float(round(size / step)), step, notional, margin, lev,
                                float(p.get("unrealizedPnl") or 0), mark, float(p.get("entryPrice") or 0)))
        out = _merge(out)                                      # separated positions on one side: one position, as the bot manages it
        upnl = sum(p.upnl for p in out)
        equity = wallet if self.wallet_includes_upnl else wallet + upnl
        return Snapshot(wallet, avail, upnl, equity, out)

    def closed_candles(self, symbol, timeframe, limit=300):
        return self._quotes().closed(self.x, symbol, timeframe, limit)

    def last_price(self, symbol):
        return self._quotes().last(self.x, symbol)

    def price_range(self, symbol, since):
        return _Quotes.range(self.x, symbol, since)

    def price_since(self, symbol, t):
        """(lowest, highest) live price since time t, when the live prices are on."""
        return self._quotes().feed.since(symbol, t) if self._quotes().feed else None

    def peek_price(self, symbol):
        """The last price already in hand for this market, without asking the exchange. None when there is none yet."""
        return self._quotes().peek(symbol)

    def history(self, symbol, timeframe, since_ms, until_ms, progress=None):
        return _history(self.x, symbol, timeframe, since_ms, until_ms, progress)

    def _quotes(self):
        if not hasattr(self, "_qc"):
            self._qc = _Quotes()
        return self._qc

    def has_symbol(self, symbol):
        m = (self.x.markets or {}).get(symbol)
        return bool(m and m.get("swap"))

    def funding_rate(self, symbol):
        return _funding(self.x, symbol)

    def top_markets(self, n=10):
        return _top(self.x, n)

    def network_info(self, code, network):
        return None

    def spot_free(self, code):
        return 0.0

    # ---- writes
    def prepare_symbol(self, symbol, leverage):
        """Isolated margin, COMBINED (one position per side, as the bot needs: a close order for the whole size is refused
        when WEEX keeps every fill as its own SEPARATED position), and the leverage."""
        self._guard()
        try:
            self.x.set_margin_mode("isolated", symbol, {"separatedType": "COMBINED"})
        except Exception:
            try:                   # WEEX did not take the combined setting with it: isolated alone (the bot warns if it is separated)
                self.x.set_margin_mode("isolated", symbol)
            except Exception:      # already set, or a position is open: not fatal
                pass
        try:
            self.x.set_leverage(int(leverage), symbol, {"marginMode": "isolated"})
        except Exception:
            pass

    def open_position(self, symbol, side, usdt, stop_pct=0.0):
        self._guard()
        px, step = self.last_price(symbol), self._step(symbol)
        contracts = math.floor(usdt / (px * step) + 1e-9)
        low = float(((self.x.market(symbol).get("limits") or {}).get("amount") or {}).get("min") or 0)
        if contracts <= 0 or contracts * step < low - 1e-12:
            raise ValueError(f"below the min. order size for {_pair(symbol)}: {usdt:.2f} USDT")
        qty = self._qty(symbol, contracts)
        params = {}
        if stop_pct and stop_pct > 0:
            stop = px * (1 - stop_pct) if side == "long" else px * (1 + stop_pct)
            params["stopLoss"] = {"triggerPrice": float(self.x.price_to_precision(symbol, stop))}
        return self._send(symbol, "market", "buy" if side == "long" else "sell", qty, None, params)

    def reduce_position(self, pos, contracts):
        self._guard()
        contracts = min(math.floor(contracts + 1e-9), pos.contracts)
        if contracts <= 0:
            return None
        return self._close(pos, "market", self._qty(pos.symbol, contracts))

    def place_limit(self, symbol, side, usdt, price):
        """A resting limit order that opens or adds to a position at `price` (a ladder's re-entry). Fills at the maker fee."""
        self._guard()
        step = self._step(symbol)
        contracts = math.floor(usdt / (price * step) + 1e-9)
        low = float(((self.x.market(symbol).get("limits") or {}).get("amount") or {}).get("min") or 0)
        if contracts <= 0 or contracts * step < low - 1e-12:
            raise ValueError(f"below the min. order size for {_pair(symbol)}: {usdt:.2f} USDT")
        return self._send(symbol, "limit", "buy" if side == "long" else "sell", self._qty(symbol, contracts),
                          float(self.x.price_to_precision(symbol, price)), {})

    def place_order(self, symbol, side, usdt, kind="market", price=None, trigger=None, tif="GTC", reduce=False, tp=None, sl=None,
                    post_only=False, max_contracts=None):
        """One order placed by hand. `side` is the position it opens or adds to (long/short); reduce=True closes part of that
        position instead. kind: market, limit (rests at `price`), trigger (a market order sent once the price reaches `trigger`)."""
        self._guard()
        if post_only:
            raise ValueError("Post only is not available on WEEX through this connection")
        step = self._step(symbol)
        ref = price if kind == "limit" else (trigger if kind == "trigger" else self.last_price(symbol))
        contracts = math.floor(usdt / (ref * step) + 1e-9)
        if max_contracts is not None:
            contracts = min(contracts, math.floor(max_contracts + 1e-9))
        low = float(((self.x.market(symbol).get("limits") or {}).get("amount") or {}).get("min") or 0)
        if contracts <= 0 or contracts * step < low - 1e-12:
            raise ValueError(f"below the min. order size for {_pair(symbol)}: {usdt:.2f} USDT")
        params = _order_params(self.x, symbol, kind, trigger, tif, reduce, tp, sl, False)
        if reduce:                                            # a close order, as the WEEX app sends it: the position side, no reduce-only flag
            params.pop("reduceOnly", None)
            params["positionSide"] = "LONG" if side == "long" else "SHORT"
        return self._send(symbol, "limit" if kind == "limit" else "market", _order_side(side, reduce), self._qty(symbol, contracts),
                          float(self.x.price_to_precision(symbol, price)) if kind == "limit" else None, params)

    def cancel_order(self, symbol, order_id, algo=False):
        """WEEX keeps trigger and stop orders on a list of their own; those are cancelled with algo=True."""
        self._guard()
        return self.x.cancel_order(str(order_id), symbol, {"trigger": True} if algo else {})

    def min_usdt(self, symbol, price):
        """The smallest order this market accepts, in USDT at `price`."""
        m = self.x.market(symbol)
        return max(_min_coins(m, 1.0) * price, _min_cost(m))

    def contract_size(self, symbol):
        return self._step(symbol)

    def order_filled(self, symbol, order_id):
        """True when the order filled, False when it was cancelled without filling, None while it is open or not known yet."""
        o = self.x.fetch_order(str(order_id), symbol)
        status = str(o.get("status") or "").lower()
        amount, filled = float(o.get("amount") or 0), float(o.get("filled") or 0)
        if status == "closed" or (amount > 0 and filled >= amount * 0.999):
            return True
        if status in ("canceled", "cancelled", "rejected", "expired"):
            return False
        return None

    def open_orders(self, symbols):
        """The orders resting on WEEX for these markets (read-only): the regular ones, and the stop orders, which WEEX lists apart."""
        symbols = list(symbols)
        return self._orders_of(symbols, False) + self._orders_of(symbols, True)

    def _orders_of(self, symbols, algo):
        """One of the two lists. With several markets one request reads every market's orders at once instead of one request per
        market, but only once that list has been seen to hold exactly the orders the market-by-market reads gave."""
        one = self._one_read[algo]
        many = len(symbols) > 2
        if many and one["ok"]:
            rows = self._orders_all(algo)
            if rows is not None:
                return [r for r in rows if r["symbol"] in symbols]
            one.update(ok=False, retry=time.time() + 600)
        rows = []
        for sym in symbols:
            try:
                got = self.x.fetch_open_orders(sym, None, None, {"trigger": True}) if algo else self.x.fetch_open_orders(sym)
            except Exception:
                if algo:                                      # the stop list is extra; the regular list is what must not fail
                    continue
                raise
            rows += _order_rows(got, lambda q: 1.0)
        if many and rows and time.time() >= one["retry"]:
            every = self._orders_all(algo)
            one.update(retry=time.time() + 600, ok=every is not None and {r["id"] for r in rows} == {r["id"] for r in every if r["symbol"] in symbols})
        return [{**r, "algo": True} for r in rows] if algo else rows

    ORDERS_PAGE = 100

    def _orders_all(self, algo):
        """Every market's resting orders in one request. None when that cannot be relied on: an error, or a full page."""
        try:
            got = self.x.fetch_open_orders(None, None, self.ORDERS_PAGE, {"type": "swap", **({"trigger": True} if algo else {})})
        except Exception:
            return None
        if len(got) >= self.ORDERS_PAGE:
            return None
        rows = _order_rows(got, lambda q: 1.0)
        return [{**r, "algo": True} for r in rows] if algo else rows

    def set_take_profit(self, pos, price):
        """A limit close order for the whole position at `price` (Close long = SELL / LONG, Close short = BUY / SHORT), so the
        exit does not depend on the bot being online. Sent as the WEEX app sends a close: the position side says which
        position it closes, with no reduce-only flag."""
        self._guard()
        return self._close(pos, "limit", self._qty(pos.symbol, pos.contracts), float(self.x.price_to_precision(pos.symbol, price)))

    def _close(self, pos, kind, qty, price=None):
        side, ps = ("sell", "LONG") if pos.side == "long" else ("buy", "SHORT")
        try:
            return self._send(pos.symbol, kind, side, qty, price, {"positionSide": ps})
        except Exception as e:                                # say exactly what was sent, so a refusal can be traced
            try:
                last = self.peek_price(pos.symbol)
            except Exception:
                last = None
            note = (f" [sent: close {pos.side} = {side.upper()} / {ps} {kind.upper()} {qty:g}" + (f" @ {price:g}" if price else "")
                    + (f", last price {last:g}" if last else "") + "]")
            try:
                e.args = ((str(e.args[0]) if e.args else str(e)) + note,) + tuple(e.args[1:])
            except Exception:
                pass
            raise

    def cancel_all_orders(self, symbols, keep_stops=False):
        """Removes the resting orders of each market and, unless keep_stops, its stop orders too. WEEX keeps the two
        kinds apart, and a stop left behind by a closed position could later close a new one."""
        self._guard()
        for s in symbols:
            for params in ([{}] if keep_stops else [{}, {"trigger": True}]):
                try:
                    self.x.cancel_all_orders(s, params)
                except Exception:
                    pass

    def transfer_to_spot(self, usdt):
        raise NotImplementedError("this version does not transfer funds on WEEX")

    def convert(self, usdt, coin):
        raise NotImplementedError("this version does not transfer funds on WEEX")

    def withdraw(self, code, amount, address, network):
        raise NotImplementedError("this version does not transfer funds on WEEX")


# ------------------------------------------------------------------ simulated exchange
class PaperExchange:
    """Simulated isolated-margin futures account. State is a plain dict so it can be saved to disk."""
    FEE, SLIP, CONVERT_COST, MAKER = 0.0005, 0.0002, 0.001, 0.0002

    def __init__(self, feed, start_usdt=0.0, state=None, mmr=0.005, fee=None, slip=None, maker=None, name="WEEX", can_bank=True):
        self.feed, self.mmr = feed, mmr
        self.NAME, self.CAN_BANK = name, can_bank                # practice mode behaves like the exchange it imitates
        self.ORDER_OPTIONS = ORDER_OPTIONS.get(str(name).lower(), ORDER_OPTIONS["weex"])
        if fee is not None:
            self.FEE = float(fee)
        if slip is not None:
            self.SLIP = float(slip)
        if maker is not None:
            self.MAKER = float(maker)
        self.s = state if state else {"wallet": float(start_usdt), "positions": {}, "spot": {}, "withdrawn": [],
                                      "exlev": {}, "orders": 0, "liquidations": 0}
        self.s.setdefault("stops", 0)
        self.s.setdefault("limits", [])                           # resting limit orders: a ladder's re-entries, and limits placed by hand
        self.s.setdefault("triggers", [])                         # hand-placed trigger orders: a market order once the price gets there

    def load(self):
        pass

    def reset(self, start_usdt):
        """Back to a fresh account with this balance: no positions, no resting orders. The dict is changed in place because the bot saves it."""
        self.s.clear()
        self.s.update({"wallet": float(start_usdt), "positions": {}, "spot": {}, "withdrawn": [], "exlev": {}, "orders": 0, "liquidations": 0,
                       "stops": 0, "limits": [], "triggers": []})

    # ---- helpers
    def _key(self, symbol, side):
        return f"{symbol}|{side}"

    def _mark(self, p, px):
        d = 1 if p["side"] == "long" else -1
        return d * p["contracts"] * p["cs"] * (px - p["entry"])

    def _free(self):
        return self.s["wallet"] - sum(p["margin"] for p in self.s["positions"].values())

    def _add(self, symbol, side, contracts, fill, fee):
        """Books a fill that opens or adds to a position. Raises ValueError when the margin is not there."""
        cs = self.feed.contract_size(symbol)
        notional = contracts * cs * fill
        lev = self.s["exlev"].get(symbol, 1.0)
        if notional / lev + notional * fee > self._free() + 1e-6:
            raise ValueError(f"insufficient available balance for {_pair(symbol)}: needs {notional / lev:,.2f} USDT margin")
        k = self._key(symbol, side)
        p = self.s["positions"].get(k)
        if p:
            tot = p["contracts"] + contracts
            p["entry"] = (p["entry"] * p["contracts"] + fill * contracts) / tot
            p["contracts"], p["margin"] = tot, p["margin"] + notional / lev
        else:
            self.s["positions"][k] = {"symbol": symbol, "side": side, "contracts": contracts, "cs": cs, "entry": fill, "margin": notional / lev, "lev": lev}
        self.s["wallet"] -= notional * fee

    def _close(self, k, contracts, fill, fee):
        """Books a fill that closes part or all of a position. Returns the contracts closed."""
        p = self.s["positions"].get(k)
        if not p:
            return 0
        contracts = min(contracts, p["contracts"])
        if contracts <= 0:
            return 0
        d = 1 if p["side"] == "long" else -1
        self.s["wallet"] += d * contracts * p["cs"] * (fill - p["entry"]) - contracts * p["cs"] * fill * fee
        p["margin"] *= 1 - contracts / p["contracts"]
        p["contracts"] -= contracts
        if p["contracts"] <= 1e-12:
            del self.s["positions"][k]
        return contracts

    def _attach(self, k, o):
        """A take-profit or stop that came with a hand-placed order goes onto the position once the order has filled."""
        p = self.s["positions"].get(k)
        if p and o.get("tp"):
            p["tp"] = float(o["tp"])
        if p and o.get("sl"):
            p["stop"] = float(o["sl"])

    def _next_id(self):
        self.s["orders"] += 1
        return f"paper-{self.s['orders']}"

    # ---- reads
    def snapshot(self):
        for o in list(self.s["limits"]):                             # resting orders fill at their own price, at the maker fee
            px = self.feed.last_price(o["symbol"])
            k = self._key(o["symbol"], o["side"])
            if o.get("reduce"):                                      # a hand-placed limit that closes part of a position
                if k not in self.s["positions"]:
                    self.s["limits"].remove(o)                       # nothing left to close: a reduce-only order is dropped
                elif (o["side"] == "long" and px >= o["price"]) or (o["side"] == "short" and px <= o["price"]):
                    self.s["limits"].remove(o)
                    self._close(k, o["contracts"], o["price"], self.MAKER)
                    self._filled(o)
                continue
            if (o["side"] == "long" and px <= o["price"]) or (o["side"] == "short" and px >= o["price"]):
                self.s["limits"].remove(o)
                try:
                    self._add(o["symbol"], o["side"], o["contracts"], o["price"], self.MAKER)
                    self._attach(k, o)
                    self.s["fills"] = self.s.get("fills", 0) + 1
                    self._filled(o)
                except ValueError:
                    pass                                             # no margin left: the exchange would reject it
        for o in list(self.s["triggers"]):                           # trigger orders become market orders when the price gets there
            px = self.feed.last_price(o["symbol"])
            if (o["dir"] > 0 and px >= o["trigger"]) or (o["dir"] < 0 and px <= o["trigger"]):
                self.s["triggers"].remove(o)
                k, buying = self._key(o["symbol"], o["side"]), (o["side"] == "long") != bool(o.get("reduce"))
                fill = px * (1 + self.SLIP if buying else 1 - self.SLIP)
                if o.get("reduce"):
                    self._close(k, o["contracts"], fill, self.FEE)
                else:
                    try:
                        self._add(o["symbol"], o["side"], o["contracts"], fill, self.FEE)
                        self._attach(k, o)
                    except ValueError:
                        pass
        out = []
        for k in list(self.s["positions"]):
            p = self.s["positions"][k]
            px = self.feed.last_price(p["symbol"])
            notional = p["contracts"] * p["cs"] * px
            upnl = self._mark(p, px)
            tp = p.get("tp")
            if tp and ((p["side"] == "long" and px >= tp) or (p["side"] == "short" and px <= tp)):
                d = 1 if p["side"] == "long" else -1                 # the resting sale order filled at its price
                self.s["wallet"] += d * p["contracts"] * p["cs"] * (tp - p["entry"]) - p["contracts"] * p["cs"] * tp * self.MAKER
                self.s["tps"] = self.s.get("tps", 0) + 1
                del self.s["positions"][k]
                continue
            stop = p.get("stop")
            if stop and ((p["side"] == "long" and px <= stop) or (p["side"] == "short" and px >= stop)):
                fill = px * (1 - self.SLIP if p["side"] == "long" else 1 + self.SLIP)      # stop hit: closed at market
                d = 1 if p["side"] == "long" else -1
                self.s["wallet"] += d * p["contracts"] * p["cs"] * (fill - p["entry"]) - p["contracts"] * p["cs"] * fill * self.FEE
                self.s["stops"] += 1
                del self.s["positions"][k]
                continue
            if p["margin"] + upnl <= self.mmr * notional:            # liquidated: the posted margin is gone
                self.s["wallet"] -= p["margin"]
                self.s["liquidations"] += 1
                del self.s["positions"][k]
                continue
            out.append(Position(p["symbol"], p["side"], p["contracts"], p["cs"], notional, p["margin"], p["lev"], upnl, px, p["entry"]))
        upnl = sum(p.upnl for p in out)
        used = sum(p.margin for p in out)
        return Snapshot(self.s["wallet"], self.s["wallet"] - used, upnl, self.s["wallet"] + upnl, out)

    def closed_candles(self, symbol, timeframe, limit=300):
        return self.feed.closed_candles(symbol, timeframe, limit)

    def last_price(self, symbol):
        return self.feed.last_price(symbol)

    def has_symbol(self, symbol):
        f = getattr(self.feed, "has_symbol", None)
        return f(symbol) if f else True

    def funding_rate(self, symbol):
        f = getattr(self.feed, "funding_rate", None)
        return f(symbol) if f else None

    def top_markets(self, n=10):
        f = getattr(self.feed, "top_markets", None)
        return f(n) if f else []

    def network_info(self, code, network):
        return {"withdraw": True, "fee": 1.0, "min": 10.0, "all": [network]}

    def spot_free(self, code):
        return float(self.s["spot"].get(code, 0.0))

    # ---- writes
    def prepare_symbol(self, symbol, leverage):
        self.s["exlev"][symbol] = float(leverage)

    def price_range(self, symbol, since):
        f = getattr(self.feed, "price_range", None)
        return f(symbol, since) if f else None

    def price_since(self, symbol, t):
        f = getattr(self.feed, "price_since", None)
        return f(symbol, t) if f else None

    def peek_price(self, symbol):
        f = getattr(self.feed, "peek_price", None)
        return f(symbol) if f else self.feed.last_price(symbol)

    def min_usdt(self, symbol, price):
        """The smallest order the practice account accepts: the same as the exchange whose prices it uses."""
        f = getattr(self.feed, "min_usdt", None)
        return f(symbol, price) if f else self.feed.contract_size(symbol) * price

    def open_position(self, symbol, side, usdt, stop_pct=0.0):
        px = self.feed.last_price(symbol)
        fill = px * (1 + self.SLIP if side == "long" else 1 - self.SLIP)
        cs = self.feed.contract_size(symbol)
        contracts = math.floor(usdt / (px * cs))
        if contracts <= 0 or contracts * cs * px < self.min_usdt(symbol, px) * (1 - 1e-9):
            raise ValueError(f"below the min. order size for {_pair(symbol)}: {usdt:.2f} USDT")
        notional = contracts * cs * fill
        lev = self.s["exlev"].get(symbol, 1.0)
        if notional / lev + notional * self.FEE > self.snapshot().available + 1e-6:
            raise ValueError(f"insufficient available balance for {_pair(symbol)}: needs {notional / lev:,.2f} USDT margin")
        k = self._key(symbol, side)
        p = self.s["positions"].get(k)
        if p:
            tot = p["contracts"] + contracts
            p["entry"] = (p["entry"] * p["contracts"] + fill * contracts) / tot
            p["contracts"], p["margin"] = tot, p["margin"] + notional / lev
        else:
            self.s["positions"][k] = {"symbol": symbol, "side": side, "contracts": contracts, "cs": cs, "entry": fill,
                                      "margin": notional / lev, "lev": lev}
        if stop_pct and stop_pct > 0:
            e = self.s["positions"][k]["entry"]
            self.s["positions"][k]["stop"] = e * (1 - stop_pct) if side == "long" else e * (1 + stop_pct)
        self.s["wallet"] -= notional * self.FEE
        self.s["orders"] += 1
        return {"id": f"paper-{self.s['orders']}", "contracts": contracts}

    def reduce_position(self, pos, contracts):
        k = self._key(pos.symbol, pos.side)
        p = self.s["positions"].get(k)
        if not p:
            return None
        contracts = min(math.floor(contracts), p["contracts"])
        if contracts <= 0:
            return None
        px = self.feed.last_price(pos.symbol)
        fill = px * (1 - self.SLIP if p["side"] == "long" else 1 + self.SLIP)
        d = 1 if p["side"] == "long" else -1
        self.s["wallet"] += d * contracts * p["cs"] * (fill - p["entry"]) - contracts * p["cs"] * fill * self.FEE
        p["margin"] *= 1 - contracts / p["contracts"]
        p["contracts"] -= contracts
        if p["contracts"] <= 0:
            del self.s["positions"][k]
        self.s["orders"] += 1
        return {"id": f"paper-{self.s['orders']}", "contracts": contracts}

    def contract_size(self, symbol):
        return self.feed.contract_size(symbol)

    def order_filled(self, symbol, order_id):
        oid = str(order_id)
        if oid in self.s.get("filled_ids", []):
            return True
        if any(o.get("id") == oid for o in self.s["limits"] + self.s["triggers"]):
            return None
        return False

    def _filled(self, o):
        ids = self.s.setdefault("filled_ids", [])
        ids.append(o.get("id"))
        del ids[:-2000]

    def place_limit(self, symbol, side, usdt, price):
        cs = self.feed.contract_size(symbol)
        contracts = math.floor(usdt / (price * cs))
        if contracts <= 0 or contracts * cs * price < self.min_usdt(symbol, price) * (1 - 1e-9):
            raise ValueError(f"below the min. order size for {_pair(symbol)}: {usdt:.2f} USDT")
        oid = self._next_id()
        self.s["limits"].append({"id": oid, "symbol": symbol, "side": side, "contracts": contracts, "price": float(price)})
        return {"id": oid, "contracts": contracts}

    def place_order(self, symbol, side, usdt, kind="market", price=None, trigger=None, tif="GTC", reduce=False, tp=None, sl=None,
                    post_only=False, max_contracts=None):
        """One order placed by hand, simulated the way the exchange treats it. `side` is the position it opens or adds to;
        reduce=True closes part of that position instead. Returns {"id", "contracts", "filled", "resting"}."""
        px, cs = self.feed.last_price(symbol), self.feed.contract_size(symbol)
        ref = price if kind == "limit" else (trigger if kind == "trigger" else px)
        contracts = math.floor(usdt / (ref * cs) + 1e-9)
        if max_contracts is not None:
            contracts = min(contracts, math.floor(max_contracts + 1e-9))
        k = self._key(symbol, side)
        if reduce:
            p = self.s["positions"].get(k)
            if not p:
                raise ValueError("that position is not open")
            contracts = min(contracts, p["contracts"])
        if contracts <= 0 or (not reduce and contracts * cs * ref < self.min_usdt(symbol, ref) * (1 - 1e-9)):
            raise ValueError(f"below the min. order size for {_pair(symbol)}: {usdt:.2f} USDT")
        buying = (side == "long") != bool(reduce)
        extra = {"tp": float(tp) if tp and not reduce else None, "sl": float(sl) if sl and not reduce else None}
        oid = self._next_id()
        if kind == "trigger":
            self.s["triggers"].append({"id": oid, "symbol": symbol, "side": side, "contracts": contracts, "trigger": float(trigger),
                                       "dir": 1 if trigger >= px else -1, "reduce": bool(reduce), **extra})
            return {"id": oid, "contracts": contracts, "filled": 0, "resting": True}
        fill = px * (1 + self.SLIP if buying else 1 - self.SLIP)
        if kind == "limit":
            marketable = price >= px if buying else price <= px
            if post_only and marketable:
                raise ValueError("a Post only order must rest in the order book; at this price it would fill immediately")
            if not marketable:
                if tif in ("IOC", "FOK"):                            # nothing to fill at that price: the exchange cancels it at once
                    return {"id": oid, "contracts": contracts, "filled": 0, "resting": False}
                self.s["limits"].append({"id": oid, "symbol": symbol, "side": side, "contracts": contracts, "price": float(price),
                                         "reduce": bool(reduce), "hand": True, **extra})
                return {"id": oid, "contracts": contracts, "filled": 0, "resting": True}
            fill = min(fill, price) if buying else max(fill, price)  # never worse than the limit price
        if reduce:
            done = self._close(k, contracts, fill, self.FEE)
        else:
            self._add(symbol, side, contracts, fill, self.FEE)
            self._attach(k, extra)
            done = contracts
        return {"id": oid, "contracts": done, "filled": done, "resting": False, "price": fill}

    def cancel_order(self, symbol, order_id, algo=False):
        oid = str(order_id)
        if oid.startswith(("tp|", "stop|")):                         # the target or the stop that sits on a position
            kind, key = oid.split("|", 1)
            p = self.s["positions"].get(key)
            field = "tp" if kind == "tp" else "stop"
            if not p or not p.get(field):
                raise ValueError("that order is no longer open")
            p.pop(field)
            return {"id": oid}
        for name in ("limits", "triggers"):
            for o in self.s[name]:
                if o.get("id") == oid and o["symbol"] == symbol:
                    self.s[name].remove(o)
                    return {"id": oid}
        raise ValueError("that order is no longer open")

    def open_orders(self, symbols):
        rows = []
        for o in self.s["limits"]:
            if o["symbol"] in symbols:
                qty = o["contracts"] * self.feed.contract_size(o["symbol"])
                rows.append({"symbol": o["symbol"], "side": _order_side(o["side"], o.get("reduce")), "price": o["price"], "trigger": None,
                             "qty": qty, "usdt": qty * o["price"], "reduce": bool(o.get("reduce")), "id": o.get("id", "")})
        for o in self.s["triggers"]:
            if o["symbol"] in symbols:
                qty = o["contracts"] * self.feed.contract_size(o["symbol"])
                rows.append({"symbol": o["symbol"], "side": _order_side(o["side"], o.get("reduce")), "price": None, "trigger": o["trigger"],
                             "qty": qty, "usdt": qty * o["trigger"], "reduce": bool(o.get("reduce")), "id": o["id"], "algo": True})
        for k, p in self.s["positions"].items():
            if p["symbol"] in symbols:
                qty, close = p["contracts"] * p["cs"], "sell" if p["side"] == "long" else "buy"
                if p.get("tp"):
                    rows.append({"symbol": p["symbol"], "side": close, "price": p["tp"], "trigger": None, "qty": qty, "usdt": qty * p["tp"], "reduce": True, "id": "tp|" + k})
                if p.get("stop"):
                    rows.append({"symbol": p["symbol"], "side": close, "price": None, "trigger": p["stop"], "qty": qty, "usdt": qty * p["stop"], "reduce": True,
                                 "id": "stop|" + k, "algo": True})
        return rows

    def set_take_profit(self, pos, price):
        k = self._key(pos.symbol, pos.side)
        p = self.s["positions"].get(k)
        if p:
            p["tp"] = float(price)
            return {"id": "tp|" + k}

    def cancel_all_orders(self, symbols, keep_stops=False):
        self.s["limits"] = [o for o in self.s["limits"] if o["symbol"] not in symbols]
        if not keep_stops:                                           # trigger orders go with the stops, as on the exchange
            self.s["triggers"] = [o for o in self.s["triggers"] if o["symbol"] not in symbols]
        for p in self.s["positions"].values():
            if p["symbol"] in symbols:
                p.pop("tp", None)

    def transfer_to_spot(self, usdt):
        snap = self.snapshot()
        if usdt > snap.available + 1e-9:
            raise ValueError("insufficient available balance to transfer")
        self.s["wallet"] -= usdt
        self.s["spot"]["USDT"] = self.s["spot"].get("USDT", 0.0) + usdt

    def convert(self, usdt, coin):
        if usdt > self.s["spot"].get("USDT", 0.0) + 1e-9:
            raise ValueError("not enough USDT in spot")
        self.s["spot"]["USDT"] -= usdt
        self.s["spot"][coin] = self.s["spot"].get(coin, 0.0) + usdt * (1 - self.CONVERT_COST)

    def withdraw(self, code, amount, address, network):
        if amount > self.s["spot"].get(code, 0.0) + 1e-9:
            raise ValueError("insufficient balance to withdraw")
        self.s["spot"][code] -= amount
        self.s["withdrawn"].append({"code": code, "amount": amount, "address": address, "network": network})
        return {"id": f"paper-w{len(self.s['withdrawn'])}"}


def _history(x, symbol, timeframe, since_ms, until_ms, progress=None):
    """Candles [t, open, high, low, close, volume] from since_ms to until_ms, fetched in pages (WEEX gives 100 at a time)."""
    dur = int(x.parse_timeframe(timeframe) * 1000)
    out, t = [], int(since_ms)
    while t < until_ms:
        gate = getattr(x, "gate", None)                       # past candles are never urgent: they wait while the bot needs WEEX's allowance
        if gate:
            gate()
        rows = x.fetch_ohlcv(symbol, timeframe, t, 100)
        rows = sorted((r for r in rows if t <= r[0] < until_ms), key=lambda r: r[0])
        if rows:
            out += [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5] or 0)] for r in rows if not out or r[0] > out[-1][0]]
        t += 100 * dur
        if progress:
            progress(min(1.0, (t - since_ms) / max(1, until_ms - since_ms)))
    return out


class LiveFeed:
    """Public market data of the chosen exchange for paper mode. Needs no API key."""

    def __init__(self, client=None, exchange="weex"):
        if client is None:
            client = _weex_client()
        self.x, self.steps = client, exchange == "weex"
        self.x.load_markets()

    def closed_candles(self, symbol, timeframe, limit=300):
        return self._quotes().closed(self.x, symbol, timeframe, limit)

    def last_price(self, symbol):
        return self._quotes().last(self.x, symbol)

    def price_range(self, symbol, since):
        return _Quotes.range(self.x, symbol, since)

    def price_since(self, symbol, t):
        """(lowest, highest) live price since time t, when the live prices are on."""
        return self._quotes().feed.since(symbol, t) if self._quotes().feed else None

    def candles(self, symbol, timeframe, limit=200):
        """The latest candles for the chart, [t, open, high, low, close, volume], the one still open included."""
        rows = sorted(self.x.fetch_ohlcv(symbol, timeframe, None, limit), key=lambda r: r[0])
        return [[int(r[0])] + [float(v or 0) for v in r[1:6]] for r in rows][-limit:]

    def peek_price(self, symbol):
        """The last price already in hand for this market, without asking the exchange. None when there is none yet."""
        return self._quotes().peek(symbol)

    def history(self, symbol, timeframe, since_ms, until_ms, progress=None):
        return _history(self.x, symbol, timeframe, since_ms, until_ms, progress)

    def _quotes(self):
        if not hasattr(self, "_qc"):
            self._qc = _Quotes()
        return self._qc

    def contract_size(self, symbol):
        m = self.x.market(symbol)
        if self.steps:                                            # WEEX: one contract here = the smallest quantity it accepts
            return float(m["precision"]["amount"])
        return float(m.get("contractSize") or 1)

    def min_usdt(self, symbol, price):
        m = self.x.market(symbol)
        return max(_min_coins(m, 1.0 if self.steps else float(m.get("contractSize") or 1)) * price, _min_cost(m))

    def has_symbol(self, symbol):
        m = (self.x.markets or {}).get(symbol)
        return bool(m and (m.get("swap") or not self.steps))

    def funding_rate(self, symbol):
        return _funding(self.x, symbol)

    def top_markets(self, n=10):
        return _top(self.x, n)


class PriceFeed:
    """Every pair's last price, read in one request every 2 seconds while the app is being looked at (every 4
    otherwise), on its own thread and its own connection: a slow check of the bot does not hold the prices up, and the bot
    uses these prices instead of asking for its own. It slows down by itself when WEEX says most of the allowance is used, and
    stays away for a while after a refusal."""
    FAST, SLOW, FRESH, VIEWED = 2.0, 4.0, 6.0, 30.0
    BUSY, LIMIT_WAIT = 400, 15.0              # weight used in the last 10 s above which it waits for the allowance; pause after "too many requests"

    def __init__(self, ids, client=None, clock=time.time):
        self.ids, self.clock = dict(ids), clock                  # {"BTCUSDT": "BTC/USDT:USDT"}
        if client is None:
            client = _weex_client()
            client.enableRateLimit = False                        # one request every 2 seconds: paced right here
        self.x = client
        self.tick, self.at, self.viewed = {}, 0.0, -1e18
        self.ticks = collections.deque(maxlen=40)                # the last minute or two of reads, for what the price did between two checks
        self.fails, self.err, self.used = 0, None, None
        self.stop = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()
        return self

    def _loop(self):
        while not self.stop.is_set():
            self.stop.wait(self.once())

    def once(self):
        """One read. Returns how many seconds to wait before the next."""
        t0 = self.clock()
        try:
            self.read()
            self.fails, self.err = 0, None
        except Exception as e:
            self.fails += 1
            self.err = f"{type(e).__name__}: {str(e)[:160]}"
            limited = type(e).__name__ in ("RateLimitExceeded", "DDoSProtection")
            return max(self.LIMIT_WAIT if limited else 0.0, min(60.0, 2.0 ** self.fails))
        if self.used is not None and self.used >= self.BUSY:
            return 5.0                                        # slower, but still fresh enough for the bot: on older prices it would ask for its own, which costs more
        every = self.FAST if self.clock() - self.viewed < self.VIEWED else self.SLOW
        return max(0.5, every - (self.clock() - t0))

    def read(self):
        rows = self.x.contractGetCapiV3MarketTicker24hr({})
        tick = {}
        for r in rows if isinstance(rows, list) else []:
            sym = self.ids.get(r.get("symbol"))
            if not sym:
                continue
            try:
                last = float(r.get("lastPrice") or 0)
            except (TypeError, ValueError):
                continue
            if last > 0:
                tick[sym] = last
        if not tick:
            raise ValueError("no prices in the exchange's answer")
        self.tick, self.at = tick, self.clock()
        self.ticks.append((self.at, tick))
        self.used = None
        for k, v in dict(getattr(self.x, "last_response_headers", None) or {}).items():
            if str(k).lower() == "x-used-weight-10s":
                try:
                    self.used = int(float(v))
                except (TypeError, ValueError):
                    pass

    def age(self):
        return self.clock() - self.at

    def since(self, symbol, t):
        """(lowest, highest) price read since time t, or None."""
        v = [x[symbol] for at, x in list(self.ticks) if at > t and symbol in x]
        return (min(v), max(v)) if v else None

    def price(self, symbol):
        """The last price, or None when the newest read is too old to go by (the caller then asks the exchange itself)."""
        return self.tick.get(symbol) if self.age() <= self.FRESH else None


class FillWatch:
    """Notices a fill about a second after it happens: while an order could fill, it reads the open positions (a light
    request) every second, on its own thread and its own connection, and wakes the bot when one has changed. It only reads. The bot's
    regular check still looks at everything; without this it would notice the fill there."""
    EVERY, REST, BUSY = 1.0, 2.0, 400

    def __init__(self, connect, could_fill, wake, clock=time.time):
        """`connect()` gives the client to read with, `could_fill()` says whether there is anything to watch, `wake()` is called on a change."""
        self.connect, self.could_fill, self.wake, self.clock = connect, could_fill, wake, clock
        self.x, self.last, self.fails, self.err, self.stop, self.seen = None, None, 0, None, threading.Event(), 0

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()
        return self

    def _loop(self):
        while not self.stop.is_set():
            self.stop.wait(self.once())

    def once(self):
        """One look. Returns how many seconds to wait before the next."""
        t0 = self.clock()
        try:
            if not self.could_fill():
                self.last = None                              # the next look starts afresh
                return self.REST
            if self.x is None:
                self.x = self.connect()
            now = sorted((p["symbol"], p.get("side") or "", float(p.get("contracts") or 0)) for p in self.x.fetch_positions() if float(p.get("contracts") or 0) > 0)
            self.fails, self.err = 0, None
        except Exception as e:
            self.fails, self.last = self.fails + 1, None
            self.err = f"{type(e).__name__}: {str(e)[:160]}"
            limited = type(e).__name__ in ("RateLimitExceeded", "DDoSProtection")
            return max(15.0 if limited else 0.0, min(60.0, 2.0 ** self.fails))
        was, self.last = self.last, now
        if was is not None and was != now:
            self.seen += 1
            self.wake()
        for k, v in dict(getattr(self.x, "last_response_headers", None) or {}).items():
            if str(k).lower() == "x-used-weight-10s" and str(v).isdigit() and int(v) >= self.BUSY:
                return 10.0                                   # most of WEEX's allowance is used: leave the rest to the bot
        return max(0.3, self.EVERY - (self.clock() - t0))


def feed_ids(markets):
    """{the exchange's own name: ours} for its USDT perpetuals. (A spot market can carry the same name, so only swaps count.)"""
    return {m["id"]: s for s, m in (markets or {}).items() if m.get("swap") and m.get("id")}


class _Quotes:
    """Fewer requests per check. One tickers call serves every market's last price for a few seconds, and a market's candles
    are fetched again only when a new one can have closed. Both fall back to the plain request when the short cut fails."""
    TICK_SECONDS, TICK_RETRY = 4.0, 60.0

    def __init__(self):
        self.tick, self.tick_at, self.tick_bad, self.candles = {}, 0.0, 0.0, {}
        self.feed = None                                          # the live prices (PriceFeed), when the program runs them

    def peek(self, symbol):
        return (self.feed.price(symbol) if self.feed else None) or self.tick.get(symbol)

    def last(self, x, symbol):
        live = self.feed.price(symbol) if self.feed else None     # a few seconds old at most, and no request of its own
        if live:
            return live
        now = time.time()
        if now - self.tick_at > self.TICK_SECONDS and now - self.tick_bad > self.TICK_RETRY:
            try:
                rows = x.fetch_tickers(None, {"type": "swap"})
                self.tick = {k: float(v["last"]) for k, v in rows.items() if v.get("last")}
                self.tick_at = now
            except Exception:
                self.tick, self.tick_bad = {}, now
        if now - self.tick_at <= self.TICK_SECONDS + 1 and symbol in self.tick:
            return self.tick[symbol]
        rows = sorted(x.fetch_ohlcv(symbol, "1m", None, 2), key=lambda r: r[0])
        return float(rows[-1][4])

    def closed(self, x, symbol, timeframe, limit):
        dur, now = x.parse_timeframe(timeframe) * 1000, x.milliseconds()
        hit = self.candles.get((symbol, timeframe))
        if hit and hit[2] >= limit and now < hit[0]:
            return hit[1][-limit:]
        rows = sorted(x.fetch_ohlcv(symbol, timeframe, None, limit), key=lambda r: r[0])
        out = [(int(r[0]), float(r[4]), float(r[5] or 0)) for r in rows if r[0] + dur <= now]
        if out:                                                   # the next candle closes two periods after the last closed one opened
            self.candles[(symbol, timeframe)] = (out[-1][0] + 2 * dur + 1500, out, limit)
        return out

    @staticmethod
    def range(x, symbol, since):
        """(lowest, highest) price traded since `since` (seconds), from one-minute candles including the one still open.
        None when the exchange gives nothing for that stretch."""
        minutes = int(max(0.0, x.milliseconds() / 1000 - since) // 60) + 3
        rows = [r for r in x.fetch_ohlcv(symbol, "1m", None, min(1000, minutes)) if r[0] + 60000 > since * 1000]
        if not rows:
            return None
        return min(float(r[3]) for r in rows), max(float(r[2]) for r in rows)


def _min_coins(m, coins_per_unit):
    """The smallest quantity (in coins) a market accepts: its quantity step or its stated minimum, whichever is larger."""
    step = float((m.get("precision") or {}).get("amount") or 0)
    low = float(((m.get("limits") or {}).get("amount") or {}).get("min") or 0)
    return max(step, low) * coins_per_unit


def _min_cost(m):
    return float(((m.get("limits") or {}).get("cost") or {}).get("min") or 0)


def _merge(ps):
    """Positions WEEX keeps separately on the same pair and side (isolated SEPARATED mode) added into one."""
    by = {}
    for p in ps:
        k = (p.symbol, p.side)
        if k not in by:
            by[k] = p
            continue
        a = by[k]
        c = a.contracts + p.contracts
        entry = (a.entry * a.contracts + p.entry * p.contracts) / c if c else a.entry
        by[k] = Position(a.symbol, a.side, c, a.contract_size, a.notional + p.notional, a.margin + p.margin, a.leverage,
                         a.upnl + p.upnl, a.mark, entry)
    return list(by.values())


def _closes(o):
    """A WEEX close order: a SELL on the LONG side or a BUY on the SHORT side (sent without the reduce-only flag)."""
    ps = str((o.get("info") or {}).get("positionSide") or "").upper()
    return (o.get("side"), ps) in (("sell", "LONG"), ("buy", "SHORT"))


def _order_rows(orders, coin_per_unit):
    """ccxt open orders -> the plain rows the app shows: {"symbol", "side" buy/sell, "price" (limit) or None, "trigger" (stop
    price) or None, "qty" in coins, "usdt", "reduce" (closes only), "id"}. coin_per_unit(symbol) = coins in one unit of amount."""
    rows = []
    for o in orders or []:
        try:
            amount, filled = float(o.get("amount") or 0), float(o.get("filled") or 0)
            left = float(o["remaining"]) if o.get("remaining") is not None else amount - filled
            price = float(o.get("price") or 0) or None
            trig = float(o.get("triggerPrice") or o.get("stopPrice") or o.get("stopLossPrice") or o.get("takeProfitPrice") or 0) or None
        except (TypeError, ValueError):
            continue
        ref = price or trig
        if not ref or not o.get("symbol") or o.get("side") not in ("buy", "sell"):
            continue
        qty = left * coin_per_unit(o["symbol"]) if left > 0 else None      # None: a stop for the whole position
        if qty is None and not trig:
            continue
        rows.append({"symbol": o["symbol"], "side": o["side"], "price": price, "trigger": trig, "qty": qty, "usdt": qty * ref if qty else None,
                     "reduce": bool(o.get("reduceOnly")) or _closes(o), "id": str(o.get("id") or "")})
    return rows


def _funding(x, symbol):
    """Current funding rate for one perpetual, or None when the exchange does not answer."""
    try:
        if x.has.get("fetchFundingRate"):
            r = x.fetch_funding_rate(symbol)
        else:
            r = (x.fetch_funding_rates([symbol]) or {}).get(symbol) or {}
        v = r.get("fundingRate")
        return None if v is None else float(v)
    except Exception:
        return None


def _top(x, n=10):
    """The n crypto USDT perpetuals with the most 24-hour volume (in USDT) on this exchange, biggest first:
    [{"symbol", "coin", "volume", "last", "change"}]. Stock, gold and other non-crypto perpetuals are left out."""
    rows = []
    for sym, t in (x.fetch_tickers(None, {"type": "swap"}) or {}).items():
        m = (x.markets or {}).get(sym) or {}
        if not (m.get("swap") and m.get("linear") and m.get("quote") == "USDT" and m.get("active") is not False):
            continue
        kind = str((m.get("info") or {}).get("contractType") or "PERPETUAL").upper()
        if kind != "PERPETUAL":
            continue
        try:
            vol, last = float(t.get("quoteVolume") or 0), float(t.get("last") or 0)
            chg = None if t.get("percentage") is None else float(t["percentage"]) / 100
        except (TypeError, ValueError):
            continue
        if vol > 0 and last > 0:
            rows.append({"symbol": sym, "coin": m.get("base") or sym.split("/")[0], "volume": vol, "last": last, "change": chg})
    rows.sort(key=lambda r: -r["volume"])
    return rows[:n]


def position_dict(p):
    return asdict(p)


# ------------------------------------------------------------------ what the app can switch between
EXCHANGES = {   # id: name, the keys it needs (ids in the vault), your fee rates there, whether the bot can move money out
    "weex": {"name": "WEEX", "keys": ("weex_key", "weex_secret", "weex_passphrase"), "fees": {"taker": 0.00055, "maker": 0.00018}, "can_bank": False},
}
