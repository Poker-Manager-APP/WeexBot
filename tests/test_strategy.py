"""Signal checks. The pure-Python signals the bot trades are compared, bar by bar, with independent pandas versions.
Run:  python tests/test_strategy.py     (the pandas comparison is skipped when pandas is not installed)"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import strategy as st

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


random.seed(7)
px, p = [], 100.0
for k in range(900):
    p *= 1 + random.gauss(0.0003, 0.02) + (0.004 if 300 < k < 420 else 0) - (0.005 if 600 < k < 680 else 0)
    px.append(p)

# hand-checked small cases
check("EMA trend: flat on a flat series, long on a climb, flat on a fall", st.ema_trend([100.0] * 50) == 0
      and st.ema_trend([100 * 1.01 ** k for k in range(50)]) == 1 and st.ema_trend([100 * 0.99 ** k for k in range(50)]) == 0)
check("EMA trend may short only when long_only is off", st.ema_trend([100 * 0.99 ** k for k in range(50)], long_only=False) == -1)
check("RSI of a straight climb is 100 and of a straight fall is 0", st.rsi_series([1.0 + k for k in range(30)])[-1] == 100.0
      and st.rsi_series([100.0 - k for k in range(30)])[-1] == 0.0)
fall = [100.0] * 20 + [100 - 2 * k for k in range(1, 16)]
check("RSI rule: long after a slide, out after the recovery", st.rsi(fall) == 1 and st.rsi(fall + [70 + 3 * k for k in range(1, 12)]) == 0)
calm = [100 + (0.5 if k % 2 else -0.5) for k in range(40)]
check("Bollinger: long after a close under the lower band, out back at the middle", st.bollinger(calm + [96.0]) == 1 and st.bollinger(calm + [96.0, 100.2]) == 0)
check("drop measure: -6% over 60 one-minute candles", abs(st.drop_move([100.0] * 10 + [100 - 0.1 * k for k in range(1, 61)], 60) + 0.06) < 1e-9)
check("drop measure: None when there is too little history", st.drop_move([1.0] * 60, 60) is None)
check("volume ratio: last candle against the 20 before it", st.volume_ratio([10.0] * 20 + [25.0]) == 2.5 and st.volume_ratio([10.0] * 5) is None)
P = {"signals": "ema_trend,macd,rsi", "agree": 2, "long_only": True}
climb = [100 * 1.01 ** k for k in range(120)]
check("confluence: trend and MACD agree on a steady climb -> long", st.confluence(climb, P) == 1)
check("confluence: needs the full count", st.confluence(climb, {**P, "agree": 3}) == 0)
check("confluence: one signal alone is not enough", st.confluence(climb, {"signals": "ema_trend,rsi", "agree": 2}) == 0)

try:
    import pandas as pd
except ImportError:
    pd = None
    print("SKIP pandas comparison (pandas not installed)")
if pd is not None:
    s = pd.Series(px)

    def run(fn, start=60, **kw):                      # the bot's own signal, recomputed at every bar from the closes so far
        return [fn(px[: t + 1], **kw) for t in range(start, len(px))]

    ema = ((s.ewm(span=10, adjust=False).mean() > s.ewm(span=30, adjust=False).mean()).astype(int)).tolist()[60:]
    check("EMA 10/30 matches pandas on 840 bars", run(st.ema_trend) == ema)
    line = s.ewm(span=12, adjust=False).mean() - s.ewm(span=26, adjust=False).mean()
    macd = (line > line.ewm(span=9, adjust=False).mean()).astype(int).tolist()[60:]
    check("MACD 12/26/9 matches pandas", run(st.macd) == macd)
    d = s.diff()
    up, dn = d.clip(lower=0), (-d).clip(lower=0)
    au = up.iloc[1:].ewm(alpha=1 / 14, adjust=False).mean()          # Wilder smoothing seeded differently: compare after warm-up
    ad = dn.iloc[1:].ewm(alpha=1 / 14, adjust=False).mean()
    ref = (100 - 100 / (1 + au / ad)).tolist()
    mine = st.rsi_series(px, 14)[1:]
    gap = [abs(a - b) for a, b in zip(mine, ref) if a is not None]
    check("RSI 14 matches pandas once the different seeding has washed out", max(gap[500:]) < 1e-9 and max(gap[100:]) < 0.05, f"{max(gap[500:]):.2e} {max(gap[100:]):.2e}")
    hi, lo = s.shift(1).rolling(55).max(), s.shift(1).rolling(55).min()
    xl = s.shift(1).rolling(20).min()
    state, don = 0, []
    for t in range(len(px)):
        if t >= 55:
            if state == 1 and px[t] < xl[t]:
                state = 0
            if px[t] > hi[t]:
                state = 1
            elif px[t] < lo[t]:
                state = 0
        don.append(state)
    check("breakout 55/20 matches pandas", run(st.breakout) == don[60:])
    mid, sd = s.rolling(20).mean(), s.rolling(20).std(ddof=0)
    state, bb = 0, []
    for t in range(len(px)):
        if t >= 19:
            if state == 1 and px[t] >= mid[t]:
                state = 0
            if state == 0 and px[t] < mid[t] - 2 * sd[t]:
                state = 1
        bb.append(state)
    check("Bollinger 20/2 matches pandas", run(st.bollinger) == bb[60:])
    check("signals change over the series (the comparison is not trivial)", 0 < sum(ema) < len(ema) and 0 < sum(macd) < len(macd) and sum(bb) > 0 and sum(don) > 0)

sys.exit(0 if ok else 1)
