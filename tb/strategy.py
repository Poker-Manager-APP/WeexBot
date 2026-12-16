"""Signals. Pure functions of CLOSED candle closes -> target position (-1 short, 0 flat, +1 long).

ema_trend    long while EMA(fast) is above EMA(slow), otherwise flat (or short if long_only is off)
breakout     long after a close above the highest close of the prior `entry` bars,
             out after a close below the lowest close of the prior `exit` bars (mirror for shorts)
macd         long while the MACD line is above its signal line
rsi          long after RSI falls under `rsi_low`, out when it recovers above `rsi_exit` (mirror for shorts)
bollinger    long after a close under the lower band, out at the middle band (mirror for shorts)
confluence   long only when at least `agree` of the listed signals say long (same for short)

drop_move() is the measurement used by the drop-reversal strategy, which keeps its own clock in core.py.
"""


def ema_series(closes, span):
    a = 2.0 / (span + 1.0)
    out, e = [], None
    for c in closes:
        e = c if e is None else a * c + (1 - a) * e
        out.append(e)
    return out


def ema_trend(closes, fast=10, slow=30, long_only=True):
    """Target position after the most recent closed candle."""
    if len(closes) <= slow:
        return 0
    f, s = ema_series(closes, fast)[-1], ema_series(closes, slow)[-1]
    if f > s:
        return 1
    if f < s:
        return 0 if long_only else -1
    return 0


def breakout(closes, entry=55, exit=20, long_only=True):
    """Donchian channel on closes; replays the whole series because the rule is stateful."""
    state = 0
    for t in range(len(closes)):
        if t < entry:
            continue
        c = closes[t]
        hi, lo = max(closes[t - entry:t]), min(closes[t - entry:t])
        xl, xh = min(closes[t - exit:t]), max(closes[t - exit:t])
        if state == 1 and c < xl:
            state = 0
        elif state == -1 and c > xh:
            state = 0
        if c > hi:
            state = 1
        elif c < lo:
            state = 0 if long_only else -1
    return state


def macd(closes, fast=12, slow=26, signal=9, long_only=True):
    if len(closes) <= slow + signal:
        return 0
    line = [f - s for f, s in zip(ema_series(closes, fast), ema_series(closes, slow))]
    sig = ema_series(line, signal)[-1]
    if line[-1] > sig:
        return 1
    if line[-1] < sig:
        return 0 if long_only else -1
    return 0


def rsi_series(closes, period=14):
    """Wilder's RSI. The first `period` values are None."""
    out, up, dn = [None] * len(closes), 0.0, 0.0
    for t in range(1, len(closes)):
        ch = closes[t] - closes[t - 1]
        g, l = max(ch, 0.0), max(-ch, 0.0)
        if t <= period:
            up, dn = up + g / period, dn + l / period
        else:
            up, dn = (up * (period - 1) + g) / period, (dn * (period - 1) + l) / period
        if t >= period:
            out[t] = 100.0 if dn == 0 else 100.0 - 100.0 / (1.0 + up / dn)
    return out


def rsi(closes, period=14, low=30.0, exit=50.0, long_only=True):
    state = 0
    for r in rsi_series(closes, period):
        if r is None:
            continue
        if state == 1 and r > exit:
            state = 0
        elif state == -1 and r < 100.0 - exit:
            state = 0
        if state == 0:
            if r < low:
                state = 1
            elif r > 100.0 - low and not long_only:
                state = -1
    return state


def bollinger(closes, period=20, width=2.0, long_only=True):
    state = 0
    for t in range(period - 1, len(closes)):
        w = closes[t - period + 1:t + 1]
        mid = sum(w) / period
        sd = (sum((x - mid) ** 2 for x in w) / period) ** 0.5
        c = closes[t]
        if state == 1 and c >= mid:
            state = 0
        elif state == -1 and c <= mid:
            state = 0
        if state == 0 and sd > 0:
            if c < mid - width * sd:
                state = 1
            elif c > mid + width * sd and not long_only:
                state = -1
    return state


SIGNALS = ("ema_trend", "breakout", "macd", "rsi", "bollinger")


def signal(kind, closes, p):
    lo = p.get("long_only", True)
    if kind == "ema_trend":
        return ema_trend(closes, p.get("fast", 10), p.get("slow", 30), lo)
    if kind == "breakout":
        return breakout(closes, p.get("breakout_entry", 55), p.get("breakout_exit", 20), lo)
    if kind == "macd":
        return macd(closes, p.get("macd_fast", 12), p.get("macd_slow", 26), p.get("macd_signal", 9), lo)
    if kind == "rsi":
        return rsi(closes, p.get("rsi_period", 14), p.get("rsi_low", 30.0), p.get("rsi_exit", 50.0), lo)
    if kind == "bollinger":
        return bollinger(closes, p.get("bb_period", 20), p.get("bb_width", 2.0), lo)
    raise ValueError(f"unknown signal: {kind}")


def parse_signals(text):
    return [x.strip() for x in str(text).split(",") if x.strip()]


def confluence(closes, p):
    votes = [signal(k, closes, p) for k in parse_signals(p.get("signals", ""))]
    need, longs, shorts = int(p.get("agree", 2)), votes.count(1), votes.count(-1)
    if longs >= need and longs > shorts:
        return 1
    if shorts >= need and shorts > longs and not p.get("long_only", True):
        return -1
    return 0


def target(kind, closes, p):
    return confluence(closes, p) if kind == "confluence" else signal(kind, closes, p)


def candles_needed(kind, p):
    """Closed candles a signal needs before it can say anything."""
    one = {"ema_trend": p.get("slow", 30), "breakout": p.get("breakout_entry", 55),
           "macd": p.get("macd_slow", 26) + p.get("macd_signal", 9), "rsi": p.get("rsi_period", 14) * 3,
           "bollinger": p.get("bb_period", 20)}
    if kind == "confluence":
        return max([one[k] for k in parse_signals(p.get("signals", "")) if k in one] or [1]) + 5
    return one[kind] + 5


def volume_ratio(volumes, lookback=20):
    """Last closed candle's volume divided by the average of the `lookback` candles before it. None if unknown."""
    if len(volumes) < lookback + 1:
        return None
    base = sum(volumes[-lookback - 1:-1]) / lookback
    return volumes[-1] / base if base > 0 else None


def drop_move(closes, bars):
    """Change from the close `bars` candles ago to the latest close (-0.05 = a 5% fall). None if too short."""
    if len(closes) <= bars or closes[-1 - bars] <= 0:
        return None
    return closes[-1] / closes[-1 - bars] - 1.0
