"""The settings finder: its quick simulator gives the same trades as the code that trades, the search keeps the newest days
back, and it does not recommend what does not hold up there.
Run:  python tests/test_tune.py"""
import os
import random
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tb import backtest, core, tune, vault
from tb.app import App

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


BTC = "BTC/USDT:USDT"


def candles(days, seed, vol=0.002, end=None):
    rnd, p, out, drift = random.Random(seed), 100.0, [], 0.0
    t0 = (int(end or 1_800_000_000) // 300 * 300 - days * 86400) * 1000
    for i in range(days * 288):
        if i % 96 == 0:
            drift = rnd.gauss(0, 0.00025)
        o, pts = p, [p]
        for _ in range(4):
            p *= 1 + drift / 4 + rnd.gauss(0, vol / 2)
            pts.append(p)
        out.append([t0 + i * 300_000, o, max(pts), min(pts), p, 100 + 900 * rnd.random()])
    return out


fees = {"taker": 0.0008, "maker": 0.0002, "slippage": 0.0002}
guard = {**core.DEFAULTS["guard"], "max_account_leverage": 20.0, "max_position_leverage": 20.0}
S = {**core.STRATEGY, "name": "Signal ladder BTC", "kind": "signal_ladder", "symbol": BTC, **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"],
     "risk_pct": 0.1, "fixed_pct": True, "enabled": True, "trade": True}

# ---- 1. the quick simulator against the code that trades
base = {"ladder_adds": 4, "exchange_leverage": 10}
CASES = [dict(tp_pct=0.0075, dca_pct=0.01), dict(tp_pct=0.015, dca_pct=0.005, long_only=True, dca_candle=False), dict(tp_pct=0.01, dca_pct=0.01, dca_candle=False, dca_one=False, exchange_leverage=20, ladder_adds=6),
         dict(tp_pct=0.03, dca_pct=0.02, ladder_hours=12), dict(tp_pct=0.02, dca_pct=0.015, ladder_mult=1.5, flip_on=True, flip_min_usdt=1.0), dict(tp_pct=0.01, dca_pct=0.01, range_filter=0.2, max_loss_pct=0.3),
         dict(tp_pct=0.005, dca_pct=0.0075, ladder_adds=0, same_dir_wait=0), dict(kind="range_reversal", tp_pct=0.01, dca_pct=0.01, rr_zone=0.25, rr_rsi=40.0), dict(kind="range_reversal", tp_pct=0.02, dca_pct=0.01, rr_zone=0.2, rr_rsi=35.0, flip_on=True)]
m5 = candles(11, 4, 0.0028)
sigs, first = tune.signals(S, m5, tune.reader())
liqs = 0
for c in CASES:
    s = {**S, **base, **c}
    R = backtest.run(s, m5, 1000.0, guard, fees, 0.0001)
    Q = tune.Sim(tune.params(s), tune.environment(s, 1000.0, guard, fees, 0.0001)).run(m5, tune.candidates(s, m5, sigs), first, len(m5))
    liqs += R["liquidations"]
    check(f"same result: {', '.join(f'{k} {v}' for k, v in c.items())}", abs(R["pct"] - Q["pct"]) < 1e-4 and abs(R["max_dd"] - Q["dd"]) < 1e-3 and R["trades"] == Q["trades"]
          and R["liquidations"] == Q["liq"] and R["won"] == Q["won"], f"real {R['pct']:+.5f} {R['trades']} {R['hows']} | quick {Q['pct']:+.5f} {Q['trades']}")

# ---- 2. the search
m5 = candles(34, 2)
seen = []
t = time.time()
r = tune.find(S, m5, 1000.0, guard, fees, 0.0001, progress=lambda w, x: seen.append(x))
check("about 500 settings, the newest third kept back", r["tried"] > 300 and r["learn_days"] == 20.0 and r["check_days"] == 10.0, str({k: r[k] for k in ("tried", "learn_days", "check_days")}))
check("progress only goes up, and ends at the end", seen == sorted(seen) and seen[-1] == 1.0)
check("never more leverage than yours", all(p["fields"]["exchange_leverage"] <= S["exchange_leverage"] for p in r["picks"]))
check("a pick is only called good when it made money on the kept-back days and beat yours", all(p["held"] == (p["check"]["pct"] > 0 and p["check"]["pct"] > r["current"]["check"]["pct"] and not p["check"]["liq"]
                                                                                                                and p["check"]["trades"] >= 3) for p in r["picks"]))
check("the picks differ from each other", len({(p["fields"]["tp_pct"], p["fields"]["dca_pct"], p["fields"]["ladder_adds"], p["fields"]["long_only"]) for p in r["picks"]}) == len(r["picks"]))
cut = len(m5) - 2880
a = tune.find(S, m5[:cut] + [[x[0], m5[cut][1], m5[cut][1] * 1.001, m5[cut][1] * 0.999, m5[cut][1], 1.0] for x in m5[cut:]], 1000.0, guard, fees, 0.0001)
check("what it picks does not depend on the kept-back days", [p["fields"] for p in a["picks"]] == [p["fields"] for p in r["picks"]])
now = backtest.run(S, m5, 1000.0, guard, fees, 0.0001, begin=m5[cut][0])
check("the test days are run from your balance on the real code", abs(now["pct"] - r["current"]["check"]["pct"]) < 1e-9)
check("what it offers is a valid change of settings", all(core.Bot._clean_strategy(p["fields"]) == p["fields"] for p in r["picks"]))
try:
    tune.find({**S, "kind": "grid"}, m5, 1000.0, guard, fees, 0.0001)
    check("a grid is refused", False)
except ValueError:
    check("a grid is refused", True)

# ---- 3. from the app
now_s = time.time()
past = candles(36, 5, end=now_s)


class Feed:
    def __init__(self, exchange="weex"):
        pass

    def closed_candles(self, sym, tf, limit=300):
        step = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}.get(tf, 3600)
        last = int(time.time() // step) * step
        return [((last - (limit - k) * step) * 1000, 100.0, 5.0) for k in range(limit)]

    def last_price(self, sym):
        return 100.0

    def history(self, sym, tf, since, until, progress=None):
        return [r for r in past if since <= r[0] < until] if tf == "5m" else []

    def contract_size(self, sym):
        return 0.0001

    def has_symbol(self, sym):
        return True


import threading
app = App(tempfile.mkdtemp(), os.path.join(ROOT, "config.example.toml"), env={}, sealer=vault.Plain(), make_paper_feed=Feed, start_market=lambda k: None)
bot = app.build()
bot.step()
threading.Thread(target=lambda: [bot.drain() or time.sleep(0.05) for _ in range(4000)], daemon=True).start()
sid = bot._c_strategy_add({"fields": {**core.KIND_INFO["signal_ladder"]["presets"][0]["fields"], "kind": "signal_ladder", "name": "L", "symbol": BTC}}) and bot.S["strategies"][-1]["id"]
for bad, what in (((sid, 7), "other lengths"), (("nope", 30), "a strategy that is gone")):
    try:
        app.finder_start(*bad)
        check(f"refused: {what}", False)
    except ValueError:
        check(f"refused: {what}", True)
print("   ", app.finder_start(sid, 30))
try:
    app.backtest_start(sid, 7)
    check("one test at a time", False)
except ValueError as e:
    check("one test at a time", "finder" in str(e))
app.finder_stop()
for _ in range(600):
    if not app.finder_status()["running"]:
        break
    time.sleep(0.1)
check("it can be stopped", app.finder_status()["error"] == "stopped", str(app.finder_status()))
app.finder_start(sid, 30)
for _ in range(1800):
    if not app.finder_status()["running"]:
        break
    time.sleep(0.1)
j = app.finder_status()
check("the job ends with a result", j["result"] and not j["error"] and j["result"]["symbol"] == BTC and j["progress"] == 1.0, str(j)[:300])
f = (j["result"]["picks"] or [{"fields": {"tp_pct": 0.01}}])[0]["fields"]
check("and its settings can be saved on the strategy", "L" in str(bot._c_strategy_set({"id": sid, "fields": f})) and all(next(x for x in bot.S["strategies"] if x["id"] == sid)[k] == v for k, v in f.items()))

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
