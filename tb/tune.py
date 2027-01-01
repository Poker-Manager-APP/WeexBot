"""The settings finder: tries many TP / DCA / leverage / side settings of one signal strategy on past candles and shows which
held up. Two rules keep it honest:
  1. It picks on the older two thirds of the days only. The newest third is kept back, and every pick is then run on those
     days, which it has never seen. A setting that only fitted the past falls apart there.
  2. The numbers shown come from backtest.run, the same code that trades. The quick simulator below only decides which few
     settings are worth that slower run (its rules are checked against the real code in tests/test_tune.py)."""
import math
import time

from . import backtest, core

TPS = (0.005, 0.0075, 0.01, 0.015, 0.02, 0.03, 0.05, 0.08)
STEPS = (0.005, 0.0075, 0.01, 0.015, 0.02, 0.03, 0.04, 0.06)
LEARN = 2 / 3
MMR = 0.005                                           # the practice exchange's maintenance margin
MIN_TRADES = 6                                        # fewer on the learning days says more about luck than about the settings


def signals(s, m5, bot_fast, progress=None, stop=None):
    """What the strategy would have read at each 5-minute candle (the signals change only when a candle closes).
    Returns one (fast signals or None) per candle, in the bot's own form."""
    sym, feed = s["symbol"], backtest.Replay(s["symbol"], m5, 1.0)
    out = [None] * len(m5)
    first = next((i for i, r in enumerate(m5) if r[0] >= m5[0][0] + backtest.WARMUP_DAYS * 86_400_000), len(m5))
    for i in range(first, len(m5)):
        feed.t, feed.px = m5[i][0] / 1000 + 1, m5[i][1]
        out[i] = bot_fast(feed, sym, feed.t)
        if i % 40 == 0:
            time.sleep(0.001)                         # let the bot's own thread in
            if progress and i % 400 == 0:
                progress((i - first) / max(1, len(m5) - first))
            if stop and stop():
                raise RuntimeError("stopped")
    return out, first


def reader():
    """The bot's own signal reader, without the rest of the bot."""
    b = core.Bot.__new__(core.Bot)
    b._slow = {}

    def fast(feed, sym, now):
        b.ex = feed
        return core.Bot._fast(b, sym, now)
    return fast


def candidates(s, m5, sigs):
    """For each candle: which side the signals allow (+1, -1, 0), and what a range reversal needs to judge the price itself."""
    out = [(0, 0.0, 0.0)] * len(m5)
    if s["kind"] != "range_reversal":
        need = int(s["fast_agree"])
        for i, f in enumerate(sigs):
            if f and f["fresh"] and f["unit"] > 0:
                d = 1 if f["up"] >= need else -1 if f["down"] >= need else 0
                out[i] = (d, f["lo"], f["hi"])
        return out
    feed, b = backtest.Replay(s["symbol"], m5, 1.0), core.Bot.__new__(core.Bot)
    b.ex, both, last, kept = feed, {**s, "long_only": False}, None, (0, 0.0, 0.0)
    for i, f in enumerate(sigs):
        if not f or not f["fresh"] or f["unit"] <= 0:
            continue
        slot = m5[i][0] // 900_000
        if slot != last:                              # everything but the price itself changes with the 15-minute candle
            last, feed.t = slot, m5[i][0] / 1000 + 1
            q = [x[1] for x in feed.closed_candles(s["symbol"], "15m", 300)]
            lo, hi = min(q[-96:]), max(q[-96:])
            d = 0
            for px in (lo, hi):                       # at the very bottom and top of the range, would RSI and the band agree?
                d = d or core.Bot._entry(b, both, s["symbol"], f, px)["d"]
            kept = (d, lo, hi)
        out[i] = kept
    return out


class Sim:
    """The signal ladder on past candles, four prices per candle as in the backtest. p: settings (fixed-% TP and DCA step);
    env: money, fees, smallest order. Each price is one check of the bot, in the bot's own order: read the account (orders
    fill), put the TP and DCA orders in place, then look for a reason to close or to open."""

    def __init__(self, p, env):
        self.p, self.env = p, env
        self.w = [p["mult"] ** k for k in range(int(p["adds"]) + 1)]
        self.L = core.Bot._sl_leverage(p["lev"], p["step"], self.w)
        self.wallet, self.pos, self.last = float(env["start"]), None, (0, -1e18)          # last: (side, time) of the last exit
        self.trades, self.liqs = [], 0

    def look(self, px):
        """The account at this price: DCA orders fill, then the TP order, then liquidation. Returns "tp", "liq" or None."""
        o, env = self.pos, self.env
        d = o["d"]
        if o["rest"]:
            left = []
            for k, lv, q in o["rest"]:
                if d * (px - lv) <= 0:
                    o["avg"] = (o["avg"] * o["qty"] + lv * q) / (o["qty"] + q)
                    o["qty"] += q
                    o["margin"] += q * lv / self.L
                    self.wallet -= q * lv * env["maker"]
                    o["in"], o["new"] = max(o["in"], k + 1), True
                else:
                    left.append((k, lv, q))
            o["rest"] = left
            self.setliq()
        if o["tp"] and d * (px - o["tp"]) >= 0:
            self.wallet += d * o["qty"] * (o["tp"] - o["avg"]) - o["qty"] * o["tp"] * env["maker"]
            return "tp"
        if d * (px - o["liq"]) <= 0:
            self.wallet -= o["margin"]
            self.liqs += 1
            return "liq"
        return None

    def setliq(self):
        o = self.pos
        m = o["margin"] / o["qty"]
        o["liq"] = (o["avg"] - m) / (1 - MMR) if o["d"] > 0 else (o["avg"] + m) / (1 + MMR)

    def pnl(self, px, fee):
        o = self.pos
        if o["d"] > 0:
            v = o["qty"] * px * (1 - fee) - o["cost"]
        else:
            v = o["qty"] * (o["avg"] - px) - (o["cost"] - o["spent"]) - o["qty"] * px * fee
        return max(-o["spent"] / self.L, v)

    def end(self, how, px, fee, t):
        o = self.pos
        self.trades.append((o["t0"], t, o["d"], how, -o["spent"] / self.L if how == "liq" else self.pnl(px, fee), o["in"]))
        self.pos, self.last = None, (o["d"], t)

    def point(self, t, px, c):
        """One check of the bot at price `px`; c: this candle's (side the signals allow, 24 h low, 24 h high)."""
        o, p, env = self.pos, self.p, self.env
        if o is None:
            return self.enter(t, px, c)
        if o["gone"]:                                 # it closed right after the last check: booked now
            return self.end(o["gone"], o["tp"], env["maker"], t)
        how = self.look(px)
        if how:
            return self.end(how, o["tp"], env["maker"], t)
        d, slot, sent = o["d"], int(t // 900), False
        gate, adds = p["candle"], int(p["adds"])
        if o["wake"] and t >= o["wake"]:
            o["wake"], o["new"] = 0, True
        if o["new"]:                                  # the position changed, or a new candle lets the next DCA order out
            if o["in"] > o["rungs"]:
                o["slot"] = slot
            hold = gate and o["slot"] == slot
            if hold and o["in"] <= adds:
                o["wake"] = (slot + 1) * 900 + 1
            o["tp"], o["rest"] = o["avg"] * (1 + d * p["tp"]), []
            if not hold:
                for k in range(o["in"], adds + 1):
                    if gate and d * (px - o["levels"][k - 1]) < 0:
                        o["levels"][k - 1] = px       # past its price after a candle's wait: it buys at the price now
                    lv, size = o["levels"][k - 1], o["sizes"][k]
                    q = math.floor(size / (lv * env["cs"]) + 1e-12) * env["cs"]
                    if size >= core.MIN_ORDER_USDT and q > 0 and q * lv >= env["min"](lv) * (1 - 1e-9):
                        o["rest"].append((k, lv, q))
                        if gate or p["one"]:
                            break
            o["rungs"], o["new"], sent = o["in"], False, True
            o["spent"] = o["qty"] * o["avg"]
            o["cost"] = o["spent"] + o["sizes"][0] * env["cost_side"] + max(0.0, o["spent"] - o["sizes"][0]) * env["maker"]
        how = None
        if d * (px - o["tp"]) >= 0:
            how = "tp"
        elif t - o["t0"] >= p["hours"] * 3600:
            how = "time"
        elif p["max_loss"] and self.pnl(px, env["cost_side"]) <= -p["max_loss"] * o["budget"]:
            how = "max loss"
        elif p["flip"] and self.side(px, c) == -d and self.pnl(px, env["cost_side"]) > p["flip_min"] and not (self.last[0] == -d and t < self.last[1] + p["wait"] * 60):
            how = "flip"
        if how:
            f = px * (1 - d * env["slip"])
            self.wallet += d * o["qty"] * (f - o["avg"]) - o["qty"] * f * env["taker"]
            return self.end(how, o["tp"] if how == "tp" else px, env["maker"] if how == "tp" else env["cost_side"], t)
        if sent:                                      # orders went out: the bot reads the account once more at this price
            o["gone"] = self.look(px)

    def side(self, px, c):
        """Which side the strategy would open at this price: the signals, and for a range reversal where the price is."""
        d, p = c[0], self.p
        if not d or (p["long_only"] and d < 0):
            return 0
        if p["zone"] is not None:
            lo, hi = min(c[1], px), max(c[2], px)
            at = (px - lo) / (hi - lo) if hi > lo else 0.5
            return d if (at <= p["zone"] if d > 0 else at >= 1 - p["zone"]) else 0
        return d

    def enter(self, t, px, c):
        p, env = self.p, self.env
        d = self.side(px, c)
        if not d or (self.last[0] == d and t < self.last[1] + p["wait"] * 60):
            return
        if p["range_filter"] and p["zone"] is None:
            lo, hi = min(c[1], px), max(c[2], px)
            at = (px - lo) / (hi - lo) if hi > lo else 0.5
            if (d > 0 and at >= 1 - p["range_filter"]) or (d < 0 and at <= p["range_filter"]):
                return
        budget, adds = p["risk"] * self.wallet, int(p["adds"])
        sizes = [x / sum(self.w) * budget * self.L for x in self.w]
        if min(sizes) < max(core.MIN_ORDER_USDT, env["min"](px * (1 + p["step"] * adds))) or sum(sizes) > env["room"] * self.wallet + 1e-6:
            return
        q = math.floor(sizes[0] / (px * env["cs"])) * env["cs"]
        if q <= 0 or q * px < env["min"](px) * (1 - 1e-9):
            return
        avg = px * (1 + d * env["slip"])
        self.wallet -= q * avg * env["taker"]
        self.pos = {"d": d, "t0": t, "qty": q, "avg": avg, "margin": q * avg / self.L, "budget": budget, "sizes": sizes,
                    "levels": [px * (1 - d * p["step"] * k) for k in range(1, adds + 1)], "rest": [], "tp": 0.0, "liq": 0.0, "new": True, "gone": None,
                    "in": 1, "rungs": 1, "slot": int(t // 900), "wake": 0, "spent": sizes[0], "cost": sizes[0] * (1 + env["cost_side"])}
        self.setliq()

    def quiet(self, t1, hi, lo, c):
        """True when nothing can happen inside this candle: the four checks can be skipped."""
        o, p = self.pos, self.p
        if o is None:
            return not c[0]
        d = o["d"]
        best, worst = (hi, lo) if d > 0 else (lo, hi)
        return not (o["new"] or o["gone"] or (o["wake"] and t1 + 222 >= o["wake"]) or d * (best - o["tp"]) >= 0 or d * (worst - o["liq"]) <= 0
                    or (o["rest"] and d * (worst - o["rest"][0][1]) <= 0) or t1 + 222 - o["t0"] >= p["hours"] * 3600 or p["max_loss"] or (p["flip"] and c[0] == -d))

    def run(self, m5, cand, a, b):
        start = peak = self.wallet
        dd = 0.0
        for i in range(a, b):
            r, c = m5[i], cand[i]
            t1 = r[0] / 1000 + 1
            if not self.quiet(t1, r[2], r[3], c):
                path = (r[1], r[3], r[2], r[4]) if r[4] >= r[1] else (r[1], r[2], r[3], r[4])
                for k, px in enumerate(path):
                    self.point(t1 + k * 74, px, c)
            elif self.pos is None:
                continue
            eq = self.equity(r[4])
            if eq > peak:
                peak = eq
            elif peak > 0 and 1 - eq / peak > dd:
                dd = 1 - eq / peak
            if eq <= 0:
                break
        eq = self.equity(m5[b - 1][4])
        return {"pct": eq / start - 1, "dd": dd, "trades": len(self.trades), "won": sum(1 for x in self.trades if x[4] > 0), "liq": self.liqs,
                "open": bool(self.pos and not self.pos["gone"]), "L": self.L, "list": self.trades}

    def equity(self, px):
        o = self.pos
        return self.wallet if o is None or o["gone"] else self.wallet + o["d"] * o["qty"] * (px - o["avg"])


def params(s, **over):
    """A strategy's settings in the simulator's form. `over`: tp, step, adds, lev, long_only to try instead."""
    p = {"tp": float(s["tp_pct"]), "step": float(s["dca_pct"]), "adds": int(s["ladder_adds"]), "mult": float(s["ladder_mult"]), "lev": int(s["exchange_leverage"]),
         "long_only": bool(s["long_only"]), "hours": float(s["ladder_hours"]), "wait": float(s["same_dir_wait"]), "candle": bool(s.get("dca_candle", True)),
         "one": bool(s.get("dca_one", True)), "range_filter": float(s.get("range_filter") or 0) if s["kind"] == "signal_ladder" else 0.0,
         "max_loss": float(s.get("max_loss_pct") or 0), "flip": bool(s.get("flip_on")), "flip_min": float(s.get("flip_min_usdt") or 0),
         "risk": float(s["risk_pct"]), "zone": float(s["rr_zone"]) if s["kind"] == "range_reversal" else None}
    return {**p, **over}


def environment(s, start, guard, fees, contract_size, min_usdt=None):
    slip = fees.get("slippage", 0.0002)
    least = (lambda px: min_usdt(s["symbol"], px)) if min_usdt else (lambda px: contract_size * px)
    return {"start": float(start), "taker": fees["taker"], "maker": fees["maker"], "slip": slip, "cost_side": fees["taker"] + slip, "cs": contract_size, "min": least,
            "room": min(guard["max_account_leverage"], guard["max_position_leverage"]) if guard.get("foreign_positions") == "cap" else guard["max_account_leverage"]}


def _score(r):
    return r["pct"] - r["dd"]                         # profit less the biggest drop on the way: a smooth +5% beats a wild +8%


def grid(s):
    """Every setting to try: TP x DCA step x number of DCA orders x side x leverage (yours and half of it, never more than yours)."""
    adds = sorted({2, 4, int(s["ladder_adds"])})
    levs = sorted({int(s["exchange_leverage"]), max(1, int(s["exchange_leverage"]) // 2)}, reverse=True)
    tps, steps = sorted({*TPS, float(s["tp_pct"])}), sorted({*STEPS, float(s["dca_pct"])})
    return tps, steps, adds, [True, False], levs


def find(s, m5, start, guard, fees, contract_size, min_usdt=None, progress=None, stop=None, picks=3):
    """The whole search. See the top of this file for how it is kept honest."""
    if s["kind"] not in core.SLAD:
        raise ValueError("the settings finder works for the signal ladder and range reversal strategies")
    say = progress or (lambda what, x: None)
    say("reading the signals", 0.0)
    sigs, first = signals(s, m5, reader(), lambda x: say("reading the signals", 0.3 * x), stop)
    cand = candidates(s, m5, sigs)
    split = first + int((len(m5) - first) * LEARN)
    split -= split % 3
    env = environment(s, start, guard, fees, contract_size, min_usdt)
    tps, steps, adds, sides, levs = grid(s)
    rows, seen, total, k = {}, {}, len(tps) * len(steps) * len(adds) * len(sides) * len(levs), 0
    for ia, a in enumerate(adds):
        for side in sides:
            for lev in levs:
                for it, tp in enumerate(tps):
                    for ist, st in enumerate(steps):
                        k += 1
                        p = params(s, tp=tp, step=st, adds=a, lev=lev, long_only=side)
                        sim = Sim(p, env)
                        same = (tp, st, a, side, sim.L)   # leverage lowered to the same figure: the same trades
                        if same not in seen:
                            r = sim.run(m5, cand, first, split)
                            r.pop("list")
                            seen[same] = r
                            time.sleep(0.0005)
                        rows[(ia, side, lev, it, ist)] = seen[same]
                        if k % 25 == 0:
                            say(f"trying settings ({k:,} of {total:,})", 0.3 + 0.45 * k / total)
                            if stop and stop():
                                raise RuntimeError("stopped")
    ok = {x: r for x, r in rows.items() if r["trades"] >= MIN_TRADES and not r["liq"]}
    ranked = []
    for x, r in ok.items():                           # a setting counts for half by itself and for half by the settings next to it:
        near = [rows[(x[0], x[1], x[2], x[3] + i, x[4] + j)] for i in (-1, 0, 1) for j in (-1, 0, 1)      # a lucky spike has poor neighbours
                if (i or j) and (x[0], x[1], x[2], x[3] + i, x[4] + j) in rows]
        ranked.append((0.5 * _score(r) + 0.5 * sum(_score(q) for q in near) / max(1, len(near)), x))
    ranked.sort(key=lambda v: (-v[0], v[1][2]))
    best, keys = [], set()
    for sc, x in ranked:
        key = (tps[x[3]], steps[x[4]], adds[x[0]], x[1], rows[x]["L"])
        if key in keys or any(y[0] == x[0] and y[1] == x[1] and abs(y[3] - x[3]) <= 1 and abs(y[4] - x[4]) <= 1 for y in best):
            continue
        if rows[x]["pct"] <= 0:
            continue
        keys.add(key)
        best.append(x)
        if len(best) == picks:
            break

    done, runs = 0, 2 * (len(best) + 1)

    def real(st):
        """The learning days and the kept-back days on the code that trades, each from the same starting balance."""
        nonlocal done
        out = {}
        for what, lo, hi in (("learn", first, split), ("check", split, len(m5))):
            base = done
            r = backtest.run(st, m5[:hi], start, guard, fees, contract_size, min_usdt, begin=m5[lo][0], stop=stop,
                             progress=lambda x: say("checking on the days kept back", 0.75 + 0.25 * (base + x) / runs))
            out[what] = {"pct": r["pct"], "pnl": r["pnl"], "dd": r["max_dd"], "trades": r["trades"], "won": r["won"], "liq": r["liquidations"], "open": len(r["open"]),
                         "open_pnl": r["open_pnl"], "days": r["days"]}
            done += 1
        return out

    cur = {"fields": {k: s.get(k) for k in ("fixed_pct", "tp_pct", "dca_pct", "vol_target", "vol_step", "ladder_adds", "exchange_leverage", "long_only")}, **real(s)}
    out = []
    for x in best:
        f = {"fixed_pct": True, "tp_pct": tps[x[3]], "dca_pct": steps[x[4]], "ladder_adds": adds[x[0]], "exchange_leverage": x[2], "long_only": x[1]}
        r = real({**s, **f})
        c = r["check"]
        out.append({"fields": f, "L": rows[x]["L"], **r, "held": bool(c["pct"] > 0 and c["pct"] > cur["check"]["pct"] and not c["liq"] and c["trades"] >= 3)})
    say("done", 1.0)
    return {"symbol": s["symbol"], "name": s.get("name"), "tried": len(seen), "start": float(start), "current": cur, "picks": out,
            "learn_days": round((split - first) / 288, 1), "check_days": round((len(m5) - split) / 288, 1), "check_from": m5[split][0] / 1000,
            "hold": {"learn": m5[split - 1][4] / m5[first][1] - 1, "check": m5[-1][4] / m5[split][1] - 1},
            "profitable": sum(1 for r in seen.values() if r["pct"] > 0), "held": sum(1 for x in out if x["held"]), "time": time.time()}
