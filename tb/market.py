"""The market picture: what a coin is doing across exchanges, spot and perpetuals, refreshed about once a minute.

Source: the free Coinalyze API (https://api.coinalyze.net/v1/doc). One free key gives, for exchanges a US connection
cannot read directly as well:
    spot and perp   taker buy volume against total volume  -> buy share over 15m / 1h / 4h / 24h
    perp            open interest (USD) and its change, funding, long/short ratio, liquidations long vs short (USD)
    both            price, and the perp's premium over spot

The key is read from COINALYZE_API_KEY in the .env file. The free limit is 40 calls a minute and every symbol in a
request counts as one call, so the work is spread out: flow numbers each minute, the slower numbers every five.
Everything here runs on its own thread; the bot only ever reads the finished picture.
"""
import collections
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://api.coinalyze.net/v1"
SPOT_VENUES = ("Binance", "Coinbase", "OKX", "Bybit", "Kraken")           # order of preference; the first three found are used
PERP_VENUES = ("Binance", "Bybit", "OKX", "Hyperliquid", "Bitget")
QUOTES = ("USDT", "USD", "USDC")
WINDOWS = {"15m": 900, "1h": 3600, "4h": 14400, "24h": 86400}
PER_GROUP = 3
STALE = 600            # a picture older than this is not used for decisions


class Busy(Exception):
    """The per-minute call allowance is used up; the work is tried again on the next pass."""


class Coinalyze:
    def __init__(self, key, opener=None, clock=time.time, budget=36):
        self.key, self.opener, self.clock, self.budget = key, opener or urllib.request.urlopen, clock, budget
        self.used = collections.deque()            # times of the calls made in the last minute
        self.wait_until = 0.0

    def room(self):
        now = self.clock()
        while self.used and now - self.used[0] >= 60:
            self.used.popleft()
        return 0 if now < self.wait_until else self.budget - len(self.used)

    def get(self, path, symbols=None, **params):
        cost = len(symbols) if symbols else 1
        if self.room() < cost:
            raise Busy()
        if symbols:
            params["symbols"] = ",".join(symbols)
        url = f"{BASE}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, headers={"api_key": self.key, "accept": "application/json"})
        self.used.extend([self.clock()] * cost)
        try:
            with self.opener(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                self.wait_until = self.clock() + float(e.headers.get("Retry-After") or 30)
                raise Busy()
            if e.code == 401:
                raise RuntimeError("Coinalyze refused the API key (check COINALYZE_API_KEY in .env)")
            raise RuntimeError(f"Coinalyze answered HTTP {e.code} for {path}")


def _share(history, since):
    """Taker buy volume / total volume over the bars at or after `since`. None when there was no volume."""
    v = sum(float(b.get("v") or 0) for b in history if b["t"] >= since)
    bv = sum(float(b.get("bv") or 0) for b in history if b["t"] >= since)
    return bv / v if v > 0 else None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _at(history, t):
    """Close of the last bar at or before time t."""
    old = [b for b in history if b["t"] <= t]
    return float(old[-1]["c"]) if old else None


class Market:
    def __init__(self, api, clock=time.time):
        self.api, self.clock = api, clock
        self.coins, self.catalog, self.catalog_t = [], None, 0.0
        self.flow, self.slow = {}, {}              # coin -> partial results with their own timestamps
        self.pictures, self.note, self.ok_t = {}, "starting", 0.0
        self._lock, self.stop = threading.Lock(), threading.Event()

    # ---- what the bot reads
    def set_coins(self, coins):
        self.coins = list(dict.fromkeys(coins))

    def picture(self, coin):
        """The latest finished picture for a coin, or None when there is none fresh enough to act on."""
        with self._lock:
            p = self.pictures.get(coin)
        return p if p and self.clock() - p["t"] <= STALE else None

    def status(self):
        with self._lock:
            return {"note": self.note, "last_ok": self.ok_t, "coins": {c: p for c, p in self.pictures.items() if c in self.coins}}

    # ---- the work, on its own thread
    def run_forever(self, every=15):
        while not self.stop.is_set():
            try:
                self.refresh()
            except Exception as e:                 # never let this thread die
                self.note = f"error: {type(e).__name__}: {str(e)[:120]}"
            self.stop.wait(every)

    def refresh(self):
        """One pass. Work that is due runs oldest-first while the call allowance lasts, so with many coins every
        number still gets refreshed, just less often."""
        now = self.clock()
        try:
            if self.catalog is None or now - self.catalog_t > 86400:
                if self.api.room() < 3:
                    raise Busy()
                self._load_catalog(now)
            tasks = []
            for coin in self.coins:
                self._alias(coin)
                if coin in self.catalog:
                    ft, st = self.flow.get(coin, {}).get("t", 0), self.slow.get(coin, {}).get("t", 0)
                    if now - ft >= 60:
                        tasks.append((ft, "flow", coin))
                    if now - st >= 300:
                        tasks.append((st, "slow", coin))
            waiting = 0
            for _, kind, coin in sorted(tasks):
                c = self.catalog[coin]
                cost = len(c["spot"]) + len(c["perp"]) if kind == "flow" else 3 * len(c["perp"]) + sum(m["ls"] for m in c["perp"].values())
                if self.api.room() < cost:
                    waiting += 1
                    continue
                (self._flow if kind == "flow" else self._slow)(coin, now)
                self._publish(coin)
            missing = [c for c in self.coins if c not in self.catalog]
            self.note = "ok" + (" (some numbers are waiting for the per-minute call allowance)" if waiting else "") + \
                        (f" (no Coinalyze markets found for {', '.join(missing)})" if missing else "")
            self.ok_t = now
        except Busy:
            self.note = "ok (waiting for the per-minute call allowance)"
        except Exception as e:
            self.note = f"error: {str(e)[:160]}"

    def _load_catalog(self, now):
        names = {e["code"]: e["name"] for e in self.api.get("/exchanges")}
        cat = {}

        def pick(rows, venues, perp):
            for m in rows:
                if perp and not m.get("is_perpetual"):
                    continue
                if m.get("quote_asset") not in QUOTES or not m.get("has_buy_sell_data"):
                    continue
                venue = names.get(m.get("exchange"), "")
                if venue in venues:
                    slot = cat.setdefault(m["base_asset"], {"spot": {}, "perp": {}})["perp" if perp else "spot"]
                    old = slot.get(venue)
                    if old is None or QUOTES.index(m["quote_asset"]) < QUOTES.index(old["quote"]):
                        slot[venue] = {"symbol": m["symbol"], "quote": m["quote_asset"], "ls": bool(m.get("has_long_short_ratio_data"))}

        pick(self.api.get("/spot-markets"), SPOT_VENUES, False)
        pick(self.api.get("/future-markets"), PERP_VENUES, True)
        for coin, d in cat.items():                # keep the first few venues in the order of preference
            d["spot"] = {v: d["spot"][v] for v in SPOT_VENUES if v in d["spot"]}
            d["perp"] = {v: d["perp"][v] for v in PERP_VENUES if v in d["perp"]}
            d["spot"] = dict(list(d["spot"].items())[:PER_GROUP])
            d["perp"] = dict(list(d["perp"].items())[:PER_GROUP])
        self.catalog, self.catalog_t = cat, now

    def _alias(self, coin):
        """1000PEPE on futures is 1,000 PEPE. When the feed has no spot market under the contract's own name, the coin's
        markets without the multiplier (PEPE) stand in for it: buy and sell shares are the same for one coin and for a
        thousand. Only then: a coin whose real name starts with 1000 and has its own spot markets is left as it is."""
        have = self.catalog.get(coin)
        if have and have["spot"]:
            return
        m = re.match(r"^(10{3,}|1M|1K)(?=[A-Z0-9])", coin)
        bare = self.catalog.get(coin[m.end():]) if m else None
        if bare and bare["spot"]:
            own = (have or {}).get("perp") or {}              # the contract's own futures markets, priced per 1,000 (or whatever the multiplier is)
            mult = {"1M": 1e6, "1K": 1e3}.get(m.group(1)) or float(m.group(1))
            self.catalog[coin] = {"spot": bare["spot"], "perp": own or bare["perp"], "alias": coin[m.end():], "mult": mult if own else 1.0}

    def _flow(self, coin, now):
        c = self.catalog[coin]
        syms = {m["symbol"]: ("spot", v) for v, m in c["spot"].items()}
        syms.update({m["symbol"]: ("perp", v) for v, m in c["perp"].items()})
        if not syms:
            return
        rows = self.api.get("/ohlcv-history", list(syms), interval="5min", **{"from": int(now - 90000), "to": int(now)})
        out = {"t": now, "spot": {}, "perp": {}}
        for r in rows:
            grp, venue = syms.get(r.get("symbol"), (None, None))
            h = r.get("history") or []
            if grp and h:
                out[grp][venue] = {"price": float(h[-1]["c"]), "buy": {w: _share(h, now - s) for w, s in WINDOWS.items()}}
        self.flow[coin] = out

    def _slow(self, coin, now):
        perp = self.catalog[coin]["perp"]
        syms = [m["symbol"] for m in perp.values()]
        if not syms:
            self.slow[coin] = {"t": now}
            return
        span = {"from": int(now - 93600), "to": int(now)}
        oi = self.api.get("/open-interest-history", syms, interval="1hour", convert_to_usd="true", **span)
        liq = self.api.get("/liquidation-history", syms, interval="1hour", convert_to_usd="true", **span)
        fund = self.api.get("/funding-rate", syms)
        ls_syms = [m["symbol"] for m in perp.values() if m["ls"]]
        ls = self.api.get("/long-short-ratio-history", ls_syms, interval="1hour", **{"from": int(now - 10800), "to": int(now)}) if ls_syms else []
        hist = [r.get("history") or [] for r in oi]
        cur = [float(h[-1]["c"]) for h in hist if h]

        def change(ago):
            pairs = [(float(h[-1]["c"]), _at(h, now - ago)) for h in hist if h]
            pairs = [(a, b) for a, b in pairs if b]
            return sum(a for a, _ in pairs) / sum(b for _, b in pairs) - 1 if pairs else None

        def liqs(ago):
            bars = [b for r in liq for b in (r.get("history") or []) if b["t"] >= now - ago]
            return {"long": sum(float(b.get("l") or 0) for b in bars), "short": sum(float(b.get("s") or 0) for b in bars)}

        self.slow[coin] = {
            "t": now, "oi_usd": sum(cur) if cur else None, "oi_chg": {"1h": change(3600), "24h": change(86400)},
            "funding": _mean([float(r["value"]) for r in fund if r.get("value") is not None]),
            "long_short": _mean([float(r["history"][-1]["r"]) for r in ls if r.get("history")]),
            "liq_usd": {"2h": liqs(7199), "24h": liqs(86400)},             # "2h" = the current hourly bar and the one before it
        }

    def _publish(self, coin):
        f, s = self.flow.get(coin), self.slow.get(coin)
        if not f:
            return
        spot_px, perp_px = _mean([v["price"] for v in f["spot"].values()]), _mean([v["price"] for v in f["perp"].values()])
        mult = (self.catalog or {}).get(coin, {}).get("mult", 1.0)     # spot markets standing in for a contract quoted per 1,000 coins
        if spot_px and mult != 1.0:
            spot_px *= mult
        pic = {
            "t": f["t"], "coin": coin, "price": spot_px or perp_px,
            "spot": {"venues": list(f["spot"]), "buy_pct": {w: _mean([v["buy"][w] for v in f["spot"].values()]) for w in WINDOWS}},
            "perp": {"venues": list(f["perp"]), "buy_pct": {w: _mean([v["buy"][w] for v in f["perp"].values()]) for w in WINDOWS},
                     "premium": (perp_px / spot_px - 1) if spot_px and perp_px else None},
        }
        if s:
            pic["perp"].update({k: s.get(k) for k in ("oi_usd", "oi_chg", "funding", "long_short", "liq_usd")})
        with self._lock:
            self.pictures[coin] = pic


def coin_of(symbol):
    return symbol.split("/")[0].upper()


def start(key, clock=time.time):
    """Returns a running Market, or None when there is no key."""
    if not key:
        return None
    m = Market(Coinalyze(key, clock=clock), clock)
    threading.Thread(target=m.run_forever, daemon=True).start()
    return m
