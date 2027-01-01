"""The signal scorecard: following a signal on 1-minute candles, the figures on it, old signals read from the log, and the
bot handing its signals over with Advisor on and off.
Run:  python tests/test_score.py"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tb import core, score
from tb.exchange import PaperExchange

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


BTC, ETH = "BTC/USDT:USDT", "ETH/USDT:USDT"
T0 = 1_800_000_000


def minutes(t, path):
    """1-minute candles from second t: each entry of path is (high, low, close)."""
    return [[(t + 60 * k) * 1000, c, h, lo, c, 1.0] for k, (h, lo, c) in enumerate(path)]


# ---- 1. one signal
g = score.new(T0 + 20, BTC, 1, 100.0, "L", votes=5, at=0.9)
rows = minutes(T0, [(105, 95, 100), (100.4, 99.7, 100.1), (100.9, 99.9, 100.8), (101.2, 100.5, 101.0), (101.0, 98.9, 99.0)])
score.follow(g, rows)
check("the minute the signal came in is left out", g["best"] < 1.3 and g["worst"] < 1.2, str(g))
check("a long that went +0.75% before -0.75% counts as right first", score.first(g, "0.75") == 1 and g["up"]["0.75"] < g["dn"]["0.75"], str(g))
check("how far it went against it before that is kept", abs(g["dd"]["0.75"] - 0.3) < 1e-9, str(g["dd"]))
check("a distance it did not reach has no answer", "2" not in g["up"] and score.first(g, "2") == 0)
again = json.loads(json.dumps(g))
score.follow(again, rows)
check("the same candles twice change nothing", again == g)
s = score.new(T0, BTC, -1, 100.0)
score.follow(s, minutes(T0, [(100.2, 99.9, 100.0), (101.1, 98.9, 100.0)]))
check("both ways inside one minute: the bad way counts first", score.first(s, "1") == -1 and "1" in s["up"], str(s))
f = score.new(T0, BTC, -1, 100.0)
score.follow(f, minutes(T0, [(100.0, 99.0, 99.1)]))
check("a short gains when the price falls", f["best"] == 1.0 and f["up"].get("1") == 1.0 and abs(f["last"] - 0.9) < 1e-9, str(f))
late = score.new(T0, BTC, 1, 100.0)
score.follow(late, minutes(T0 + score.WINDOW, [(110, 100, 110)]))
check("nothing after the 24 hours counts", not late["up"])

# ---- 2. the card
c = score.card([g, s, {**f, "sym": ETH, "done": True}])
a = c["by"]["0.75"]
check("totals: signals, right way first, reached", a["all"]["n"] == 3 and a["all"]["right"] == 2 and a["all"]["wrong"] == 1 and a["all"]["hit"] == 3, str(a["all"]))
check("one line per coin and side", {(r["sym"], r["dir"]) for r in a["coins"]} == {(BTC, 1), (BTC, -1), (ETH, -1)})
check("one line per place in the range", [(z["zone"], z["dir"]) for z in a["zones"]] == [("top", 1)], str(a["zones"]))
check("three signals are never called better than a coin flip", a["all"]["clear"] is False)
many = [{**json.loads(json.dumps(g)), "id": str(k)} for k in range(40)]
check("40 out of 40 is", score.card(many)["by"]["0.75"]["all"]["clear"] is True)
check("an empty scorecard is fine", score.card([])["n"] == 0)
check("only known answers count as reached or not", score.card([late])["by"]["1"]["all"]["known"] == 0)

# ---- 3. the follower: one file, catching up, restarts
home = tempfile.mkdtemp()
path = os.path.join(home, "signals.json")
now = {"t": T0 + 600.0}
asked = []


def history(sym, since, until):
    asked.append((sym, since, until))
    out = []
    for k in range(int((until - since) // 60_000)):
        t = since + k * 60_000
        p = 100.0 + (t / 1000 - T0) / 3600            # +1 an hour
        out.append([t, p, p + 0.05, p - 0.05, p, 1.0])
    return out


sc = score.Scorer(path, history, clock=lambda: now["t"])
check("a signal is taken once", sc.add(score.new(T0, BTC, 1, 100.0, mode="live")) and not sc.add(score.new(T0 + 5, BTC, 1, 100.0, mode="live")))
sc.add(score.new(T0 + 30, BTC, -1, 100.0, mode="live"))
sc.round()
check("two signals on one pair share one request", len(asked) == 1, str(asked))
now["t"] += 7200
sc.round()
x = sc.sigs[0]
check("it catches up from where it was", asked[-1][1] >= (T0 + 540) * 1000 and "1" in x["up"] and not x["done"], str((asked[-1], x)))
now["t"] = T0 + score.WINDOW + 300
sc.round()
check("after 24 hours it is done", all(q["done"] for q in sc.sigs) and sc.card("live")["open"] == 0)
n = len(asked)
sc.round()
check("a finished signal is not asked about again", len(asked) == n)
sc2 = score.Scorer(path, history, clock=lambda: now["t"])
check("a restart keeps the scorecard", sc2.card()["n"] == 2 and sc2.card("live")["n"] == 2 and sc2.card("paper")["n"] == 0)


def broken(sym, since, until):
    raise ConnectionError("no route")


sc3 = score.Scorer(os.path.join(home, "b.json"), broken, clock=lambda: now["t"])
sc3.add(score.new(now["t"] - 600, BTC, 1, 100.0))
sc3.round()
check("no candles: it says why and tries again later", "no route" in sc3.card()["err"] and not sc3.sigs[0]["done"])
now["t"] += 8 * 86400
sc3.round()
check("a pair with no candles for a week is dropped, not scored", sc3.card()["n"] == 0 and sc3.sigs[0]["done"])
sc2.clear()
sc4 = score.Scorer(path, history, clock=lambda: now["t"])
check("started again by hand: old signals do not come back from the log", sc4.card()["n"] == 0 and not sc4.add(score.new(T0, BTC, 1, 100.0)))

# ---- 4. the bot hands its signals over


class Feed:
    def __init__(self):
        self.px = 100.0

    def last_price(self, sym):
        return self.px

    def closed_candles(self, sym, tf, limit=300):
        step = {"5m": 300, "15m": 900, "1h": 3600}[tf]
        last = int(clk["t"] // step) * step
        return [((last - (limit - k) * step) * 1000, 100.0 * (1 + clk["slope"] * (k - limit) * step / 900), 5.0) for k in range(limit)]

    def contract_size(self, sym):
        return 0.001


clk = {"t": T0 + 1000.0, "slope": 0.001}
sent = []
cfg = core.validate(core.merge(core.DEFAULTS, {"mode": "paper", "account": {"base_stake_usdt": 1000.0}, "strategies": [
    {"name": "Signal ladder BTC", "kind": "signal_ladder", "symbol": BTC, **core.KIND_INFO["signal_ladder"]["presets"][0]["fields"], "trade": False, "enabled": True}]}))
bot = core.Bot(cfg, PaperExchange(Feed(), start_usdt=1000.0), None, notify=lambda *x: sent.append(x), clock=lambda: clk["t"])
got = []
bot.on_signal = lambda **k: got.append(k)
bot.step()
check("Advisor off: the signal goes on the scorecard, without a message", len(got) == 1 and got[0]["d"] == 1 and got[0]["sent"] is False and got[0]["of"] == 7
      and not any(x[0] == "signal" for x in sent), str((got, sent)))
clk["t"] += 60
bot.step()
check("the same signal is not counted again at the next check", len(got) == 1)
bot.submit("advisor_on", {}, wait=0)
bot.drain()
clk["t"] += 60
bot.step()
check("Advisor on: the message is sent and scored as sent", len(got) == 2 and got[1]["sent"] is True and any(x[0] == "signal" for x in sent), str(got))
line = [e for e in bot.st["events"] if e["kind"] == "signal"][-1]
p = score.parse(line, lambda pair: BTC if pair == "BTCUSDT" else None)
check("a signal is read back from the bot's own log line", p and p["sym"] == BTC and p["dir"] == 1 and abs(p["px"] - 100.0) < 1e-6 and p["votes"] >= 5 and p["name"] == "Signal ladder BTC"
      and p["at"] is not None, f"{line} -> {p}")
check("a small price and a thousands separator are read right", score.parse({"kind": "signal", "t": 1, "msg": "1000PEPEUSDT SHORT: range reversal (3 of 3 agree). Price 0.00412345. 24 h range 0.004 to "
      "0.0042: price at 95% of it, near the top. (Range (PEPE). Advisor: no order placed.)"}, lambda q: q)["px"] == 0.00412345
      and score.parse({"kind": "signal", "t": 1, "msg": "BTCUSDT LONG: 5 of 7 signals agree. Price 88,123.4. 24 h range 87,000 to 89,000: price at 50% of it, mid-range. (x. Advisor: no order placed.)"},
                      lambda q: q)["px"] == 88123.4)
check("other log lines are not signals", score.parse({"kind": "strategy", "t": 1, "msg": line["msg"]}, lambda q: q) is None and score.parse({"kind": "signal", "t": 1, "msg": "hello"}, lambda q: q) is None)

# ---- 5. the range filter in Advisor: held back, not sent, scored apart
got.clear()
sent.clear()
bot.S["strategies"][0]["range_filter"] = 0.2
ss = bot._ss(bot.S["strategies"][0])
for k in ("salert", "strack", "sheld", "adv_t"):
    ss.pop(k, None)
clk["t"] += 3600


def sigs():
    return [x for x in sent if x[0] == "signal"]


bot.step()
check("a long at the top of the range: no message, but scored as held back", len(got) == 1 and got[0]["held"] is True and got[0]["sent"] is False and not sigs(), str((got, sent)))
check("the card says why", bot.status["strategies"][0]["rangef"]["dir"] == 1)
clk["t"] += 60
bot.step()
check("held back once, not at every check", len(got) == 1)
bot.ex.feed.px = 92.0                                  # the signals still agree, and the price is back inside its range
clk["t"] += 60
bot.step()
check("back inside the range with the signals still agreeing: now it is sent", len(got) == 2 and got[1]["held"] is False and got[1]["sent"] is True and len(sigs()) == 1, str(got))
check("and the note on the card is gone", bot.status["strategies"][0]["rangef"] is None)
bot.ex.feed.px = 100.0
clk["t"] += 3600
bot.step()
bot.ex.feed.px = 92.0
clk["t"] += 3600
bot.step()
check("the same agreement wandering in and out of the range is not sent or counted again", len(got) == 2 and len(sigs()) == 1, str(got))
clk["slope"] = -0.001
bot.ex.feed.px = 100.0
clk["t"] += 3600
bot.step()
check("a short at the bottom is held back as well", got[-1]["d"] == -1 and got[-1]["held"] is True and len(sigs()) == 1, str(got[-1]))
bot.S["strategies"][0]["range_filter"] = 0.0
clk["slope"] = 0.001
clk["t"] += 3600
bot.step()
check("filter off: a long at the top is sent as before", got[-1]["d"] == 1 and got[-1]["held"] is False and len(sigs()) == 2, str(got[-1]))
both = score.card([g, {**json.loads(json.dumps(s)), "held": True}])
check("the scorecard counts held-back signals apart", both["n"] == 1 and both["by"]["1"]["all"]["n"] == 1 and both["by"]["1"]["held"]["n"] == 1 and both["by"]["1"]["held"]["wrong"] == 1
      and sum(x["held"] for x in both["recent"]) == 1)
check("without any, there is no such line", score.card([g])["by"]["1"]["held"] is None)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
