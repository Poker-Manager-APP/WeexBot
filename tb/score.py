"""The signal scorecard: every signal the bot gives is followed for 24 hours on 1-minute candles, on its own thread and
with its own connection, and scored. For each distance (0.5% to 5%) it notes how long the price took to go that far the
signal's way, how far it went against it first, and whether it went that far AGAINST the signal first. That last one is the
honest test: with no skill at all, a price reaches +1% before -1% about half the time.
Nothing here places an order. The signals are kept in signals.json in the settings folder."""
import json
import os
import re
import threading
import time

LEVELS = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0)     # percent
WINDOW = 24 * 3600                                # how long a signal is followed
KEEP = 600                                        # signals kept
EVERY = 120                                       # seconds between two rounds while something is being followed


def new(t, symbol, d, px, name="", kind="signal_ladder", votes=None, of=7, at=None, mode="", sent=True):
    return {"id": f"{int(t)}|{symbol}|{d}|{name}", "t": float(t), "sym": symbol, "dir": 1 if d > 0 else -1, "px": float(px), "name": name, "kind": kind,
            "votes": votes, "of": of, "at": at, "mode": mode, "sent": bool(sent), "upto": 0, "best": 0.0, "worst": 0.0, "last": None,
            "up": {}, "dn": {}, "dd": {}, "done": False}


def follow(g, rows):
    """Takes the 1-minute candles [t_ms, open, high, low, close, ...] that closed since the last look into signal `g`.
    Inside one minute the order is not known: when both ways were reached in the same one, the bad way counts as first."""
    d, px, t0 = g["dir"], g["px"], g["t"] * 1000
    end = t0 + WINDOW * 1000
    for r in rows:
        if r[0] < t0 or r[0] < g["upto"]:          # the minute the signal came in is left out: part of it is from before the signal
            continue
        if r[0] >= end:
            break
        good = d * ((r[2] if d > 0 else r[3]) / px - 1) * 100
        bad = -d * ((r[3] if d > 0 else r[2]) / px - 1) * 100
        mins = round((r[0] + 60_000 - t0) / 60_000, 1)
        g["worst"] = round(max(g["worst"], bad), 4)
        for lv in LEVELS:
            k = f"{lv:g}"
            if bad >= lv and k not in g["dn"]:
                g["dn"][k] = mins
            if good >= lv and k not in g["up"]:
                g["up"][k], g["dd"][k] = mins, g["worst"]
        g["best"] = round(max(g["best"], good), 4)
        g["last"] = round(d * (r[4] / px - 1) * 100, 4)
        g["upto"] = r[0] + 60_000
    return g


def first(g, k):
    """+1: the price went k% the signal's way before it went k% against it. -1: the other way round. 0: neither yet."""
    u, a = g["up"].get(k), g["dn"].get(k)
    if u is None and a is None:
        return 0
    return 1 if a is None or (u is not None and u < a) else -1


def _median(v):
    v = sorted(v)
    return None if not v else v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2


def _row(gs, k):
    """One line of the scorecard at distance k."""
    hit = [g for g in gs if k in g["up"]]
    over = [g for g in gs if g["done"] or k in g["up"]]            # signals whose answer is known: reached it, or the 24 hours are over
    ff = [first(g, k) for g in gs]
    right, wrong = ff.count(1), ff.count(-1)
    dec = right + wrong
    return {"n": len(gs), "known": len(over), "hit": len(hit), "right": right, "wrong": wrong,
            "clear": dec >= 10 and abs(right - dec / 2) > 0.98 * dec ** 0.5,       # further from half and half than luck alone explains (95%)
            "mins": _median([g["up"][k] for g in hit]), "against": _median([g["dd"][k] for g in hit]),
            "worst": max([g["dd"][k] for g in hit], default=None)}


def zone(g):
    return None if g["at"] is None else "top" if g["at"] >= 0.8 else "bottom" if g["at"] <= 0.2 else "middle"


def card(every, recent=40):
    """What the app shows: totals, per coin and side, and by where the price was in its 24 h range, at every distance. Signals
    the range filter held back are counted apart."""
    sigs, held = [g for g in every if not g.get("held")], [g for g in every if g.get("held")]
    out = {"levels": [f"{x:g}" for x in LEVELS], "n": len(sigs), "open": sum(1 for g in sigs if not g["done"]), "since": min((g["t"] for g in sigs), default=None), "by": {}}
    coins, zones = {}, {}
    for g in sigs:
        coins.setdefault((g["sym"], g["dir"]), []).append(g)
        z = zone(g)
        if z:
            zones.setdefault((z, g["dir"]), []).append(g)
    for k in out["levels"]:
        out["by"][k] = {"held": _row(held, k) if held else None, "all": _row(sigs, k), "long": _row([g for g in sigs if g["dir"] > 0], k), "short": _row([g for g in sigs if g["dir"] < 0], k),
                        "coins": [{"sym": s, "dir": d, **_row(v, k)} for (s, d), v in sorted(coins.items(), key=lambda x: (-len(x[1]), x[0]))],
                        "zones": [{"zone": z, "dir": d, **_row(zones[(z, d)], k)} for z in ("top", "middle", "bottom") for d in (1, -1) if (z, d) in zones]}
    out["recent"] = [{**{k: g[k] for k in ("t", "sym", "dir", "px", "votes", "of", "at", "best", "worst", "last", "up", "dn", "dd", "done", "sent")}, "held": bool(g.get("held"))}
                     for g in sorted(every, key=lambda g: -g["t"])[:recent]]
    return out


LINE = re.compile(r"^(\S+) (LONG|SHORT): (?:range reversal \()?(\d) of (\d)\b.*?Price ([\d,.eE+-]+?)\. .*?price at (-?\d+)% of it", re.S)


def parse(ev, symbol_of):
    """A signal from a line of the bot's log (so signals sent before the scorecard existed are scored too), or None."""
    m = LINE.match(ev.get("msg") or "") if ev.get("kind") == "signal" else None
    if not m:
        return None
    sym = symbol_of(m[1])
    if not sym:
        return None
    name = re.search(r"\(([^()]*(?:\([^()]*\))?[^()]*)\. Advisor: no order placed\.\)\s*$", ev["msg"])
    return new(ev["t"], sym, 1 if m[2] == "LONG" else -1, float(m[5].replace(",", "")), name[1] if name else "",
               "range_reversal" if "range reversal" in ev["msg"] else "signal_ladder", int(m[3]), int(m[4]), int(m[6]) / 100)


class Scorer:
    def __init__(self, path, history, clock=time.time):
        """`history(symbol, since_ms, until_ms)` gives 1-minute candles."""
        self.path, self.history, self.clock = path, history, clock
        self.lock, self.stop, self.wake = threading.Lock(), threading.Event(), threading.Event()
        self.sigs, self.err, self.thread, self.floor = [], None, None, 0.0
        self.load()

    def load(self):
        """Reads the saved scorecard (at the start, and after a move from another computer)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                need = set(new(0, "", 1, 1.0))                # a line with a part missing (a damaged file) is left out
                self.sigs = [g for g in json.load(f) if isinstance(g, dict) and (g.get("id") == "cleared" or need <= set(g))]
        except (OSError, ValueError):
            pass
        if self.sigs and self.sigs[0].get("id") == "cleared":      # started again by hand at this time: nothing older comes back from the log
            self.floor = self.sigs.pop(0)["t"]

    def add(self, g):
        """Starts following a signal. The same one twice (from the log, say) is kept once."""
        with self.lock:
            if g["t"] < self.floor or any(x["id"] == g["id"] or (x["sym"] == g["sym"] and x["dir"] == g["dir"] and abs(x["t"] - g["t"]) < 60) for x in self.sigs):
                return False
            self.sigs.append(g)
            self.sigs.sort(key=lambda x: x["t"])
            del self.sigs[:-KEEP]
        self._save()
        self.wake.set()
        return True

    def _save(self):
        with self.lock:
            txt = json.dumps(([{"id": "cleared", "t": self.floor}] if self.floor else []) + self.sigs)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(txt)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def round(self):
        """One look at every signal still being followed. One request per pair (or a few, when it has to catch up)."""
        now = self.clock()
        until = int(now // 60 * 60_000)
        with self.lock:
            todo = {}
            for g in self.sigs:
                if not g["done"]:
                    todo.setdefault(g["sym"], []).append(json.loads(json.dumps(g)))
        changed = False
        for sym, gs in todo.items():
            if self.stop.is_set():
                return changed
            # signals far apart are caught up in separate stretches, so old ones do not fetch every minute in between
            for g in gs:
                since = max(int(g["t"] * 1000) // 60_000 * 60_000, int(g["upto"]))
                to = min(until, int(g["t"] * 1000) + WINDOW * 1000 + 60_000)
                if to > since:
                    try:
                        follow(g, self._rows(sym, since, to))
                        self.err = None
                    except Exception as e:
                        self.err = f"{type(e).__name__}: {str(e)[:160]}"
                        if now > g["t"] + 7 * 86400:              # a week of no candles (a delisted pair): no longer followed, and not scored
                            g["done"] = g["lost"] = changed = True
                        continue
                if now >= g["t"] + WINDOW + 120:
                    g["done"] = True
                changed = True
            with self.lock:
                fresh = {g["id"]: g for g in gs}
                self.sigs = [fresh.get(x["id"], x) for x in self.sigs]
        self._cache = {}
        if changed:
            self._save()
        return changed

    def _rows(self, sym, since, to):
        """Candles for one stretch; signals on the same pair close together share them within a round."""
        c = getattr(self, "_cache", None)
        if c is None:
            c = self._cache = {}
        have = c.get(sym)
        if have and have[0] <= since and have[1] >= to:
            return have[2]
        rows = self.history(sym, since, to)
        if rows or to - since < 600_000:
            c[sym] = (since, to, rows)
        else:
            raise ValueError(f"no 1-minute candles for {sym}")
        return rows

    def start(self):
        if not (self.thread and self.thread.is_alive()):
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
        return self

    def _loop(self):
        while not self.stop.is_set():
            try:
                self.round()
            except Exception as e:
                self.err = f"{type(e).__name__}: {str(e)[:160]}"
            self.wake.wait(EVERY)
            self.wake.clear()
            self.stop.wait(1.0)

    def card(self, mode=None):
        with self.lock:
            sigs = [g for g in self.sigs if not g.get("lost") and (not mode or not g["mode"] or g["mode"] == mode)]
            return {**card(sigs), "err": self.err}

    def clear(self):
        with self.lock:
            self.sigs, self.floor = [], self.clock()
        self._save()
