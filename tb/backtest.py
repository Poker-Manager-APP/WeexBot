"""Backtest: runs one strategy, with its settings as they are now, over the last 7 to 30 days of WEEX 5-minute candles on
the practice exchange, and reports what it would have done. The same code that trades decides here; only the prices are
from the past. Inside each 5-minute candle the price visits open, low, high, close (or open, high, low, close on a down
candle), so limit orders fill the way they would have, give or take what happened inside the candle."""
import bisect
import copy
import math
import time

from . import core
from .exchange import PaperExchange

WARMUP_DAYS = 4                     # candles before the test starts, so the signals have history
CAN = ("signal_ladder", "range_reversal", "grid", "ladder", "ema_trend", "breakout", "macd", "rsi", "bollinger", "confluence")
TF_MS = {"5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


class Replay:
    """The market as it was: candles that had closed by the replay's clock, and the price at that moment."""

    def __init__(self, symbol, m5, contract_size, min_usdt=None):
        self.sym, self.m5, self.cs, self._min = symbol, m5, contract_size, min_usdt
        self.t, self.px = m5[0][0] / 1000, m5[0][1]
        self.rows, self.ends = {}, {}
        for tf, dur in TF_MS.items():
            groups = {}
            for r in m5:
                g = r[0] // dur * dur
                c = groups.get(g)
                groups[g] = (g, r[4], (c[2] if c else 0.0) + r[5])
            rows = [groups[g] for g in sorted(groups)]
            self.rows[tf], self.ends[tf] = rows, [r[0] + dur for r in rows]
        self.lo_hi = [(r[0], r[3], r[2]) for r in m5]
        self.starts = [r[0] for r in m5]

    def now(self):
        return self.t

    def last_price(self, symbol):
        return self.px

    def closed_candles(self, symbol, timeframe, limit=300):
        if timeframe not in self.rows:
            return []
        k = bisect.bisect_right(self.ends[timeframe], self.t * 1000)
        return self.rows[timeframe][max(0, k - limit):k]

    def contract_size(self, symbol):
        return self.cs

    def min_usdt(self, symbol, price):
        return self._min(symbol, price) if self._min else self.cs * price

    def price_range(self, symbol, since):
        a = bisect.bisect_left(self.starts, since * 1000 - 300_000)
        b = bisect.bisect_right(self.starts, self.t * 1000)
        w = self.lo_hi[a:b - 1]
        lows, highs = [x[1] for x in w] + [self.px], [x[2] for x in w] + [self.px]
        return min(lows), max(highs)

    def top_markets(self, n=10):
        return []

    def has_symbol(self, symbol):
        return True

    def funding_rate(self, symbol):
        return None


def run(strategy, m5, start_usdt, guard, fees, contract_size, min_usdt=None, progress=None, stop=None, begin=None):
    """Replays `strategy` over `m5` ([t_ms, open, high, low, close, volume], oldest first; the first WARMUP_DAYS are history
    only, or everything before `begin` (ms) when that is given). Returns the summary, the trades and the balance curve."""
    if strategy["kind"] not in CAN:
        raise ValueError("a backtest works for the signal ladder, range reversal, grid, ladder and the chart-signal strategies")
    s = copy.deepcopy(strategy)
    s.update(enabled=True, trade=True, refresh_seconds=0)
    left_out = []
    if float(s.get("min_buy_pct") or 0) > 0:                # spot buy pressure across exchanges: no history of it to replay
        s["min_buy_pct"] = 0.0
        left_out.append("the buy-pressure filter (there is no history of it to replay)")
    for k in ("id", "group", "created"):
        s.pop(k, None)
    g = {**guard, "goal_multiple": 1000.0, "floor_on": False}                   # the strategy on its own: no account TP or trailing stop
    cfg = core.validate(core.merge(core.DEFAULTS, {"mode": "paper", "account": {"base_stake_usdt": float(start_usdt)}, "fees": dict(fees),
                                                   "guard": g, "alerts": {"daily_report": ""}, "strategies": [s]}))
    feed = Replay(s["symbol"], m5, contract_size, min_usdt)
    ex = PaperExchange(feed, start_usdt=start_usdt, fee=fees["taker"], slip=fees.get("slippage", 0.0002), maker=fees["maker"], name="WEEX", can_bank=False)
    bot = core.Bot(cfg, ex, None, notify=None, clock=feed.now)
    bot._board = lambda now: None                                               # the signals board is for the app, not the strategy
    held, block = {}, bot._sl_block

    def counted(st_, ss_, why):                                                 # why it did not trade, counted once per hour
        k = why.split(" USDT")[0][:90] if "USDT" in why else why[:90]
        hours = held.setdefault(k, {"why": why, "hours": set()})
        hours["hours"].add(int(feed.t // 3600))
        return block(st_, ss_, why)
    bot._sl_block = counted
    t_start = begin or m5[0][0] + WARMUP_DAYS * 86_400_000
    first = next(i for i, r in enumerate(m5) if r[0] >= t_start)
    curve, peak, dd, n = [], float(start_usdt), 0.0, len(m5) - first
    p0 = m5[first][1]
    for i in range(first, len(m5)):
        r = m5[i]
        path = (r[1], r[3], r[2], r[4]) if r[4] >= r[1] else (r[1], r[2], r[3], r[4])
        for k, px in enumerate(path):
            feed.t, feed.px = r[0] / 1000 + 1 + k * 74, float(px)
            bot.step()
        eq = bot.status["account"]["equity"] if bot.status and "account" in bot.status else ex.snapshot().equity
        peak = max(peak, eq)
        dd = max(dd, 1 - eq / peak if peak > 0 else 0.0)
        if (i - first) % 12 == 0:
            curve.append((int(r[0] / 1000), round(eq, 2)))
        if progress and (i - first) % 288 == 0:
            progress((i - first) / n)
        if stop and stop():
            raise RuntimeError("stopped")
    snap = ex.snapshot()
    trades = [t for t in bot.st.get("trades", []) if t.get("live")]
    won = [t for t in trades if t["usdt"] > 0]
    days = (m5[-1][0] - t_start) / 86_400_000
    ss = list(bot.st["strat"].values())[0] if bot.st["strat"] else {}
    gr = ss.get("grid") or {}
    open_pnl = sum(p.upnl for p in snap.positions)
    res = {"days": round(days, 1), "symbol": s["symbol"], "name": strategy.get("name"), "kind": s["kind"], "start": float(start_usdt),
           "end": snap.equity, "pnl": snap.equity - start_usdt, "pct": snap.equity / start_usdt - 1, "max_dd": dd,
           "trades": len(trades), "won": len(won), "closed_pnl": sum(t["usdt"] for t in trades),
           "fees": sum(float(t.get("fees") or 0) for t in trades), "best": max((t["usdt"] for t in trades), default=0.0),
           "worst": min((t["usdt"] for t in trades), default=0.0), "liquidations": sum(1 for t in trades if t.get("how") == "liquidated"),
           "open": [{"side": p.side, "upnl": p.upnl, "entry": p.entry, "notional": p.notional} for p in snap.positions], "open_pnl": open_pnl,
           "hold": p0 and (m5[-1][4] / p0 - 1), "hold_from": p0, "hold_to": m5[-1][4],
           "grid": {"rounds": sum((t.get("grid") or {}).get("rounds", 0) for t in trades) + (gr.get("rounds", 0) if gr.get("status") != "stopped" else 0),
                    "grids": sum(1 for t in trades if t.get("how") == "grid") + (1 if gr and gr.get("status") != "stopped" else 0)}
           if s["kind"] == "grid" else None,
           "hows": {}, "list": [{k: t.get(k) for k in ("t0", "t1", "dir", "how", "usdt", "entries", "first", "out")} for t in trades[-60:]],
           "curve": curve, "time": time.time(), "left_out": left_out,
           "blocked": [[v["why"], len(v["hours"])] for v in sorted(held.values(), key=lambda v: -len(v["hours"]))[:3]],
           "tested": {k: strategy.get(k) for k in ("fixed_pct", "tp_pct", "dca_pct", "vol_target", "vol_step", "tp_auto", "ladder_adds", "exchange_leverage", "risk_pct")
                      if k in strategy}}
    for t in trades:
        h = core.HOW_WORDS.get(t.get("how"), t.get("how") or "?")
        res["hows"][h] = res["hows"].get(h, 0) + 1
    if math.isnan(res["pct"]):
        res["pct"] = 0.0
    return res
