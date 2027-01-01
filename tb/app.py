"""Puts the pieces together and keeps them running: settings folder, key vault, exchange, bot, market feed and the
control app's server. The server stays up the whole time, so the app can show why the bot is not running (no
internet, a wrong key) and let you fix it from the same screen.

Files in the settings folder
    config.toml       how the bot starts the first time (created from the example on first run)
    vault.bin         app password and API keys (encrypted by Windows on Windows)
    local.json        choices made in the app that are not trading rules (mode, exchange, alerts, fees, access)
    state_weex_<mode>.json everything the bot remembers for that mode
    signals.json      every signal of the last weeks and how it turned out (the scorecard)
    bot.log           what would otherwise be printed (only when started as a program without a console)
"""
import copy
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request

from . import ai, core, dashboard, market
from . import vault as vaultmod
from .exchange import WeexExchange, PaperExchange, LiveFeed, PriceFeed, FillWatch, feed_ids, lend_markets, _weex_client, EXCHANGES, PACE_BACKTEST
from . import backtest, desktop, move, score, tune, update, __version__

MODES = ("paper", "dry_run", "live")


def notifier(topic, exchange="WEEX", app_url=""):
    """Sends phone alerts through ntfy. With the app's address known, a tap on the alert opens the app, and `actions`
    become buttons: (label, what to open) pairs, e.g. ("Open long", "order=BTC/USDT:USDT&side=long") opens the order form."""
    if not topic:
        return None
    base = (app_url or "").rstrip("/")

    def send(kind, msg, actions=None):
        h = {"Title": f"Trading bot ({exchange}): {kind}"}
        if base:
            h["Click"] = base + "/"
            if actions:
                btns = []
                for label, what in actions[:3]:
                    q = "&".join(f"{k}={urllib.parse.quote(v, safe='')}" for k, v in (x.split("=", 1) for x in what.split("&") if "=" in x))
                    btns.append(f"view, {re.sub(r'[,;]', ' ', label)}, {base}/" + (f"#{q}" if q else ""))
                h["Actions"] = "; ".join(btns)
        req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=msg.encode(), headers=h)
        urllib.request.urlopen(req, timeout=10).read()
    return send


def next_check(now, every):
    """When the bot looks again: after `every` seconds, or right after the next 5-minute candle has closed when that is sooner."""
    close = (now // 300 + 1) * 300 + core.SETTLE + 0.3
    if close - 300 > now:                                           # a candle closed a moment ago and is not read yet
        close -= 300
    return min(now + every, close)


class App:
    def __init__(self, home, example_config, env=None, sealer=None, make_paper_feed=LiveFeed, start_market=market.start,
                 make_weex=WeexExchange, make_prices=PriceFeed):
        self.home = home
        os.makedirs(home, exist_ok=True)
        self.config_path = os.path.join(home, "config.toml")
        if not os.path.exists(self.config_path):
            shutil.copyfile(example_config, self.config_path)
        self.vault = vaultmod.Vault(os.path.join(home, "vault.bin"), sealer=sealer, env=env)
        self._paper_feed, self._weex, self._start_market = make_paper_feed, make_weex, start_market
        self._make_prices, self.price_feed, self.fills = make_prices, None, None
        self.bot, self.feed, self.cfg, self.server = None, None, None, None
        self.note, self.mode, self.fail = "starting", "paper", None
        self.restart, self.quit = threading.Event(), threading.Event()
        self._wipe, self._move = False, None
        self.scorer = score.Scorer(os.path.join(home, "signals.json"), self._minutes)
        self._job_lock = threading.Lock()

    # ---- settings kept outside the trading rules
    def _local(self):
        p = os.path.join(self.home, "local.json")
        if os.path.exists(p):
            with open(p) as f:
                return json.load(f)
        return {}

    def _write_local(self, d):
        tmp = os.path.join(self.home, "local.json.tmp")
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, os.path.join(self.home, "local.json"))

    def load_cfg(self):
        cfg = core.load_config(self.config_path)
        loc = self._local()
        for sec in ("alerts", "fees", "dashboard"):               # choices made in the app win over config.toml
            cfg[sec].update(loc.get(sec) or {})
        cfg["poll_seconds"] = loc.get("poll_seconds", cfg["poll_seconds"])
        core.validate(cfg)
        cfg["mode"] = loc.get("mode", cfg["mode"])
        if cfg["mode"] not in MODES:
            raise ValueError("mode must be paper, dry_run or live")
        cfg["dashboard"]["password"] = "set" if self.vault.has_password() else ""     # the bot only needs to know that control is on
        return cfg

    # ---- which exchange
    def exchange(self):
        return "weex"                                              # the only exchange (Toobit was removed in v2.22)

    def exchange_info(self):
        cur = self.exchange()
        return {"exchange": cur, "exchanges": [{"id": k, "name": v["name"], "keys": list(v["keys"]), "can_bank": v["can_bank"], "current": k == cur,
                                                "fees": dict(v["fees"])} for k, v in EXCHANGES.items()]}

    def _missing_keys(self, exid=None):
        prof = EXCHANGES[exid or self.exchange()]
        need = "API key, secret and passphrase" if len(prof["keys"]) == 3 else "API key and secret"
        return None if all(self.vault.key(k) for k in prof["keys"]) else f"add the {prof['name']} {need} first"

    def set_exchange(self, name):
        """Only in practice mode, so a live account is never left unwatched by a switch. The bot restarts on the new
        exchange in practice mode, with that exchange's fee rates."""
        if name not in EXCHANGES:
            raise ValueError("the bot runs on WEEX only")
        if name == self.exchange():
            raise ValueError(f"the bot is already on {EXCHANGES[name]['name']}")
        d = self._local()
        if d.get("mode", self.mode) != "paper" or self.mode != "paper":
            raise ValueError("switch to Demo mode first: the exchange can only be changed there")
        prof = EXCHANGES[name]
        d["exchange"] = name
        d["fees"] = {**(d.get("fees") or {}), **prof["fees"]}
        self._write_local(d)
        self.restart.set()
        f = prof["fees"]
        return (f"exchange set to {prof['name']}; the bot is restarting in Demo mode on {prof['name']} prices. "
                f"Fees are set to {100 * f['taker']:g}% taker and {100 * f['maker']:g}% maker; change them under Fees if your rates differ")

    def _state_path(self, mode, exid=None):
        exid = exid or self.exchange()
        return os.path.join(self.home, f"state_{exid}_{mode}.json")

    def set_mode(self, mode):
        if mode not in MODES:
            raise ValueError("mode must be paper, dry_run or live")
        if mode != "paper" and self._missing_keys():
            raise ValueError(self._missing_keys())
        d = self._local()
        d["mode"] = mode
        self._write_local(d)
        self.restart.set()
        return f"mode set to {mode}; the bot is restarting in that mode"

    # ---- program settings set in the app (alerts, fees, check interval, access)
    def app_settings(self):
        cfg = self.load_cfg()
        return {**self.exchange_info(), "alerts": dict(cfg["alerts"]), "fees": dict(cfg["fees"]), "poll_seconds": cfg["poll_seconds"],
                "home_network": cfg["dashboard"]["host"] != "127.0.0.1", "session_hours": cfg["dashboard"]["session_hours"], "port": cfg["dashboard"]["port"],
                "folder": self.home, "version": __version__, "update_repo": self._repo(), "can_update": update.can_update(), "cloud": bool(update.managed()),
                "took": getattr(self.bot, "took", None), "prices": self._price_note(),
                "can_boot": desktop.frozen() and sys.platform == "win32", "boot_start": self._boot(), "keep_awake": bool(self._local().get("keep_awake"))}

    def _price_note(self):
        f = self.price_feed
        return None if not f else {"age": round(min(f.age(), 1e6), 1), "err": f.err, "used": f.used, "every": f.FAST,
                                    "fills": self.fills and {"err": self.fills.err, "seen": self.fills.seen}}

    def _boot(self):
        try:
            return bool(desktop.boot_task())
        except Exception:
            return False

    version = __version__

    def _repo(self):
        return str(self._local().get("update_repo") or update.DEFAULT_REPO)

    def update_check(self):
        return {**update.check(self._repo()), "repo": self._repo(), "can_update": update.can_update()}

    def update_install(self):
        """Downloads and checks the newer WeexBot.exe, then closes the program; the swap script starts the new one."""
        root = update.managed()
        v = update.install_managed(self._repo(), self.home, root) if root else update.install(self._repo(), self.home)
        try:
            if self.bot:
                self.bot.log("control", f"updating to v{v}: the program restarts in about half a minute. Orders on the exchange stay where they are", alert=True)
        except Exception:
            pass
        update.close_soon(self)
        return f"v{v} downloaded and checked. The bot restarts with it in about half a minute: reload this page then"

    # ---- moving to another computer
    def move_out(self):
        """Turns this bot off for good (until someone turns it on here) and gives the file that moves everything, keys excepted."""
        bot = self.bot
        if bot and self.mode != "paper" and not bot.S.get("off"):
            r = bot.submit("bot_off", {}, 20.0)
            if not r.get("ok") or not bot.S.get("off"):
                raise ValueError("the bot could not be turned off just now, so nothing was exported: try again in a moment")
        if bot:
            bot.submit("note", {"msg": "the move file was downloaded"}, 5.0)      # (every command ends with the state written to disk)
        self.scorer._save()
        return move.pack(self.home, __version__)

    def move_in(self, data):
        """Takes a move file. The bot restarts with it, switched off."""
        what = move.check(data)
        self._move = data
        self.restart.set()
        return (f"{what['strategies']} strategies and everything the bot knew are moved in from v{what['from']}. The bot restarts with them, switched off"
                + (". Add the WEEX keys under Settings > API keys next" if what["mode"] != "paper" and self._missing_keys() else "")
                + ". Turn it on here only when the other one is off")

    def set_app_settings(self, ch):
        """ch may hold: ntfy_topic, heartbeat_url, fees {..}, poll_seconds, home_network, session_hours. Returns what was done."""
        d, done, restart_bot, restart_web = self._local(), [], False, False
        if any(k in ch for k in ("ntfy_topic", "heartbeat_url", "app_url", "daily_report")):
            al = dict(d.get("alerts") or {})
            if "app_url" in ch:
                u = str(ch["app_url"]).strip().rstrip("/")
                if u and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?", u):
                    raise ValueError("the app's address must look like https://bot.example.com")
                al["app_url"] = u
                done.append("alert buttons open " + (u or "nothing"))
            if "daily_report" in ch:
                r = str(ch["daily_report"]).strip()
                m = re.fullmatch(r"(\d{1,2}):(\d{2})", r)
                if r and not (m and int(m[1]) < 24 and int(m[2]) < 60):
                    raise ValueError("the daily report time is written like 21:00 (24-hour clock), or left empty for off")
                al["daily_report"] = f"{int(m[1]):02d}:{m[2]}" if r else ""
                done.append("daily report " + (f"at {al['daily_report']}" if r else "off"))
            if "ntfy_topic" in ch:
                t = str(ch["ntfy_topic"]).strip()
                if t and not re.fullmatch(r"[A-Za-z0-9_-]{12,64}", t):
                    raise ValueError("the alert name must be 12 to 64 letters, digits, - or _ (it works like a password: anyone who knows it can read your alerts)")
                al["ntfy_topic"] = t
                done.append("phone alerts " + ("on" if t else "off"))
            if "heartbeat_url" in ch:
                u = str(ch["heartbeat_url"]).strip()
                if u and not (u.startswith("https://") and len(u) <= 300 and " " not in u):
                    raise ValueError("the monitor address must start with https://")
                al["heartbeat_url"] = u
                done.append("outside monitor " + ("on" if u else "off"))
            d["alerts"] = al
        if "fees" in ch:
            try:
                fees = {k: float(v) for k, v in (ch["fees"] or {}).items() if k in core.DEFAULTS["fees"]}
            except (TypeError, ValueError):
                raise ValueError("fees must be numbers")
            if not all(0 <= v < 0.01 for v in fees.values()):
                raise ValueError("each fee must be between 0% and 1%")
            d["fees"] = {**(d.get("fees") or {}), **fees}
            done.append("fees updated")
            restart_bot = True
        if "poll_seconds" in ch:
            try:
                n = int(ch["poll_seconds"])
            except (TypeError, ValueError):
                raise ValueError("the refresh interval must be a whole number of seconds")
            if not 5 <= n <= 600:
                raise ValueError("the refresh interval must be between 5 and 600 seconds")
            d["poll_seconds"] = n
            done.append(f"checks every {n} s")
            restart_bot = True
        if "keep_awake" in ch:
            d["keep_awake"] = bool(ch["keep_awake"])
            if getattr(self, "awake", None):
                self.awake.on = d["keep_awake"]
            done.append("this computer " + ("stays awake while the bot runs" if d["keep_awake"] else "may sleep again as Windows decides"))
        if "boot_start" in ch:
            if not (desktop.frozen() and sys.platform == "win32"):
                raise ValueError("starting with Windows works for the packaged program (WeexBot.exe) on Windows")
            if ch["boot_start"]:
                desktop.boot_task(True)
                if desktop.autostart():
                    desktop.autostart(False)                        # the sign-in start would only open a second window: the boot task covers it
                done.append("a window opened on this computer: type your Windows password there, then press Check again here")
            else:
                desktop.boot_task(False)
                done.append("the bot no longer starts with Windows")
        if "update_repo" in ch:
            r = str(ch["update_repo"]).strip().strip("/")
            r = re.sub(r"^https?://github\.com/", "", r)
            if r and not update.valid_repo(r):
                raise ValueError("the update source must be a GitHub repository written as owner/name")
            d["update_repo"] = r
            done.append("update source " + (r or "cleared"))
        if "home_network" in ch or "session_hours" in ch or "port" in ch:
            db = dict(d.get("dashboard") or {})
            if "port" in ch:
                try:
                    port = int(ch["port"])
                except (TypeError, ValueError):
                    raise ValueError("the port must be a whole number")
                if not 1024 <= port <= 65535:
                    raise ValueError("the port must be between 1024 and 65535")
                if port != self.load_cfg()["dashboard"]["port"]:
                    db["port"] = port
                    done.append(f"the app moves to port {port}: open http://localhost:{port}/ from now on")
            if "home_network" in ch:
                db["host"] = "0.0.0.0" if ch["home_network"] else "127.0.0.1"
                done.append("home network access " + ("on" if ch["home_network"] else "off"))
            if "session_hours" in ch:
                try:
                    h = float(ch["session_hours"])
                except (TypeError, ValueError):
                    raise ValueError("session length must be a number of hours")
                if not 1 <= h <= 720:
                    raise ValueError("session length must be between 1 and 720 hours")
                db["session_hours"] = h
                done.append(f"a sign-in lasts {h:g} h")
            d["dashboard"] = db
            restart_web = True
        if not done:
            raise ValueError("nothing to change")
        self._write_local(d)
        cfg = self.load_cfg()
        if self.cfg is not None:
            self.cfg["alerts"] = cfg["alerts"]                      # alerts take effect at once
        if self.bot:
            self.bot.notify = notifier(cfg["alerts"]["ntfy_topic"], EXCHANGES[self.exchange()]["name"], cfg["alerts"].get("app_url", ""))
        if restart_bot:
            self.restart.set()
        if restart_web and self.server:
            threading.Thread(target=self._reserve, daemon=True).start()
        return "; ".join(done)

    # ---- backtest: one strategy over past candles, on a side thread
    def backtest_status(self):
        b = getattr(self, "_bt", None) or {}
        return {k: b.get(k) for k in ("running", "step", "progress", "result", "error", "id", "days", "name")}

    def _testing(self):
        """The bot and the strategy a backtest or a settings search is for. One of them runs at a time."""
        if not self.bot:
            raise ValueError("the bot is not running yet")
        if (getattr(self, "_bt", None) or {}).get("running"):
            raise ValueError("a backtest is already running")
        if (getattr(self, "_fi", None) or {}).get("running"):
            raise ValueError("the settings finder is running: wait for it to finish, or stop it")
        return self.bot

    def backtest_start(self, sid, days, fields=None):
        bot = self._testing()
        s = next((x for x in bot.S["strategies"] if x["id"] == sid), None)
        if not s:
            raise ValueError("that strategy is gone")
        if s["kind"] not in backtest.CAN:
            raise ValueError(f"a backtest does not work for {core.KIND_INFO[s['kind']]['label']}")
        days = int(days)
        if days not in (7, 14, 30):
            raise ValueError("pick 7, 14 or 30 days")
        s = dict(s)
        if fields:                                                    # a what-if: other settings for this run only; the strategy is not changed
            if not isinstance(fields, dict):
                raise ValueError("bad settings")
            f = core.Bot._clean_strategy({k: v for k, v in fields.items() if k not in ("kind", "symbol", "name", "trade", "enabled")})
            s.update(f)
            try:
                core.validate_settings({**copy.deepcopy(bot.S), "strategies": [s]})
            except ValueError as e:
                raise ValueError(str(e).replace("settings problems:\n  - ", ""))
        eq = (bot.status or {}).get("equity") or bot.S["account"]["base_stake_usdt"]      # the account's equity now
        job = self._bt = {"running": True, "step": "getting candles", "progress": 0.0, "id": sid, "days": days, "name": s["name"], "result": None, "error": None}
        args = (copy.deepcopy(s), days, float(eq), copy.deepcopy(bot.S["guard"]), dict(self.cfg["fees"]))
        threading.Thread(target=self._bt_run, args=(job,) + args, daemon=True).start()
        return f"backtest of {s['name']} over {days} days started"

    def _past_feed(self):
        """A connection of its own for past candles (backtests, the settings finder, the scorecard): the bot's is left alone."""
        with self._job_lock:
            if getattr(self, "_bt_feed", None) is None:
                mine = self._client()
                self._bt_feed = LiveFeed(lend_markets(mine, _weex_client())) if mine is not None and self._paper_feed is LiveFeed else self._paper_feed()
                if hasattr(getattr(self._bt_feed, "x", None), "rateLimit"):
                    self._bt_feed.x.rateLimit = PACE_BACKTEST         # and a smaller share of what WEEX allows
                    self._bt_feed.x.gate = self._make_room
            return self._bt_feed

    PAST_MAX = 300                                                    # requests for past candles wait above this much of WEEX's 500 per 10 seconds

    def _make_room(self, sleep=time.sleep):
        """Called before each page of past candles: waits (20 seconds at most) while the allowance is mostly used."""
        for _ in range(20):
            f = self.price_feed
            if self.quit.is_set() or not f or f.age() > 15 or (f.used or 0) < self.PAST_MAX:
                return
            sleep(1.0)

    def _client(self):
        """The running bot's own connection, or None."""
        ex = getattr(self.bot, "ex", None)
        return getattr(ex, "x", None) or getattr(getattr(ex, "feed", None), "x", None)

    def _past(self, sym, days, progress=None):
        """5-minute candles of the last `days` days plus what the signals need before them."""
        f = self._past_feed()
        now_ms = int(time.time() // 300 * 300 * 1000)
        since = now_ms - (days + backtest.WARMUP_DAYS) * 86_400_000
        cache = getattr(self, "_bt_cache", None) or {}
        cache = self._bt_cache = {k: v for k, v in cache.items() if time.time() - v[0] < 3600}      # an hour, every coin tested
        c = cache.get(sym)
        if c and c[1] <= since:
            m5 = [r for r in c[2] if r[0] >= since]
        else:
            m5 = f.history(sym, "5m", since, now_ms, progress)
            cache[sym] = (time.time(), since, m5)
        if len(m5) < (backtest.WARMUP_DAYS + 1) * 288 * 0.9:
            raise ValueError(f"{self.exchange_info().get('name', 'the exchange')} gave too few candles for {core._pair(sym)} ({len(m5)})")
        return m5, f

    def _minutes(self, sym, since_ms, until_ms):
        """1-minute candles for the scorecard. The last 16 hours come in one light request, older ones in pages."""
        f, need = self._past_feed(), int(time.time() * 1000 - since_ms) // 60_000 + 2
        if need <= 990 and hasattr(f, "candles"):
            return [r for r in f.candles(sym, "1m", need) if since_ms <= r[0] < until_ms]
        return f.history(sym, "1m", since_ms, until_ms)

    # ---- the price chart
    CHART_TF = {"5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}

    def candles(self, sym, tf):
        """What the chart draws: the last 150 candles of one pair, the one still open included. Kept for a few seconds."""
        if tf not in self.CHART_TF:
            raise ValueError("that candle length is not available")
        if not re.fullmatch(r"[A-Za-z0-9]{1,30}/USDT:USDT", str(sym or "")):
            raise ValueError("that is not a futures pair")
        kept = self.__dict__.setdefault("_chart", {})
        hit = kept.get((sym, tf))
        if not hit or time.time() - hit[0] > 4:
            f = self._past_feed()
            if not f.has_symbol(sym):
                raise ValueError("WEEX has no such futures pair")
            if len(kept) > 60:
                kept.clear()
            hit = kept[(sym, tf)] = (time.time(), f.candles(sym, tf, 150))
        return {"symbol": sym, "tf": tf, "secs": self.CHART_TF[tf], "rows": hit[1]}

    # ---- settings finder: many settings of one strategy over past candles, checked on days it did not learn from
    def finder_status(self):
        b = getattr(self, "_fi", None) or {}
        return {k: b.get(k) for k in ("running", "step", "progress", "result", "error", "id", "days", "name")}

    def finder_start(self, sid, days):
        bot = self._testing()
        s = next((x for x in bot.S["strategies"] if x["id"] == sid), None)
        if not s:
            raise ValueError("that strategy is gone")
        if s["kind"] not in core.SLAD:
            raise ValueError("the settings finder works for the signal ladder and range reversal strategies")
        days = int(days)
        if days not in (30, 60):
            raise ValueError("pick 30 or 60 days")
        eq = float((bot.status or {}).get("equity") or bot.S["account"]["base_stake_usdt"])
        job = self._fi = {"running": True, "step": "getting candles", "progress": 0.0, "id": sid, "days": days, "name": s["name"], "result": None, "error": None, "stop": False}
        threading.Thread(target=self._fi_run, args=(job, copy.deepcopy(s), days, eq, copy.deepcopy(bot.S["guard"]), dict(self.cfg["fees"])), daemon=True).start()
        return f"the settings finder is looking at {core._pair(s['symbol'])} over {days} days"

    def finder_stop(self):
        job = getattr(self, "_fi", None) or {}
        if not job.get("running"):
            raise ValueError("the settings finder is not running")
        job["stop"] = True
        return "stopping the settings finder"

    def _fi_run(self, job, s, days, eq, guard, fees):
        try:
            m5, f = self._past(s["symbol"], days, lambda x: job.update(progress=0.2 * x))
            if len(m5) < (backtest.WARMUP_DAYS + 12) * 288:
                raise ValueError(f"there are only {len(m5) // 288} days of candles for {core._pair(s['symbol'])}: too few to keep some back for the check")
            job["result"] = tune.find(s, m5, eq, guard, fees, f.contract_size(s["symbol"]), getattr(f, "min_usdt", None),
                                      progress=lambda what, x: job.update(step=what, progress=0.2 + 0.8 * x), stop=lambda: job["stop"] or self.quit.is_set())
        except Exception as e:
            job["error"] = "stopped" if job["stop"] else str(e)[:300] if isinstance(e, ValueError) else f"{type(e).__name__}: {str(e)[:200]}"
        finally:
            job.update(running=False, step="done", progress=1.0)

    def _bt_run(self, job, s, days, eq, guard, fees):
        try:
            sym = s["symbol"]
            m5, f = self._past(sym, days, lambda x: job.update(progress=0.5 * x))
            job.update(step="running the strategy", progress=0.5)
            job["result"] = backtest.run(s, m5, eq, guard, fees, f.contract_size(sym), getattr(f, "min_usdt", None),
                                         progress=lambda x: job.update(progress=0.5 + 0.5 * x))
        except Exception as e:
            job["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        finally:
            job.update(running=False, step="done", progress=1.0)

    def learn_url(self, url):
        """The address the app was opened at through the tunnel, kept for the buttons on phone alerts when none is set."""
        if self.cfg is None or (self.cfg["alerts"].get("app_url") or getattr(self, "_learned", None) == url):
            return
        self._learned = url
        try:
            self.set_app_settings({"app_url": url})
        except Exception:
            pass

    def _reserve(self):
        time.sleep(0.6)                                             # let the answer to this request go out first
        old = self.server
        old.shutdown()
        old.server_close()
        self.serve()

    def reset_mode(self):
        """Throws away this mode's strategies, rules and history and starts it again from the built-in defaults."""
        self._wipe = True
        self.restart.set()
        return f"{self.mode} is being reset to the built-in defaults"

    def test_alert(self):
        al = self.load_cfg()["alerts"]
        if not al["ntfy_topic"]:
            raise ValueError("phone alerts are off: set them up first")
        notifier(al["ntfy_topic"], EXCHANGES[self.exchange()]["name"], al.get("app_url", ""))(
            "test", "Test alert from your trading bot. If you can read this on your phone, alerts work."
            + (" The button opens the app." if al.get("app_url") else ""), [("Open the app", "")])
        return "test alert sent"

    # ---- keys
    def apply_key(self, kid):
        """Puts a saved (or removed) key to use without a full restart where that is possible."""
        if kid == "coinalyze":
            if self.feed:
                self.feed.stop.set()
            self.feed = self._start_market(self.vault.key("coinalyze"))
            if self.bot:
                self.bot.market = self.feed
            return "market feed " + ("started" if self.feed else "switched off")
        if kid == "anthropic":
            k = self.vault.key("anthropic")
            if self.bot:
                self.bot.ask = ai.make_ask(k) if k else None
            return "AI decisions " + ("can run" if k else "are off (no key)")
        prof = EXCHANGES[self.exchange()]
        if kid not in prof["keys"]:
            return "it is used when the exchange is switched to " + next((v["name"] for v in EXCHANGES.values() if kid in v["keys"]), "it")
        if self.mode != "paper" or self.bot is None:              # (not running: it was waiting for exactly this)
            self.restart.set()
            return f"the bot is restarting with the new {prof['name']} key"
        return "it is used once the mode is Read-only or LIVE"

    # ---- building one running bot
    def build(self):
        cfg = self.load_cfg()
        mode, fees = cfg["mode"], cfg["fees"]
        exid = self.exchange()
        prof = EXCHANGES[exid]
        state_path = self._state_path(mode, exid)
        saved = {}
        if os.path.exists(state_path):
            with open(state_path) as f:
                saved = json.load(f)
        if mode == "paper":
            feed = self._paper_feed(exchange=exid)
            start = ((saved.get("settings") or {}).get("account") or {}).get("base_stake_usdt", cfg["account"]["base_stake_usdt"])
            ex = PaperExchange(feed, start_usdt=start, state=saved.get("paper"),
                               fee=fees["taker"], slip=fees["slippage"], maker=fees["maker"], name=prof["name"], can_bank=prof["can_bank"])
        else:
            creds = [self.vault.key(k) for k in prof["keys"]]
            if not all(creds):
                raise RuntimeError(f"the {prof['name']} API key{', secret and passphrase' if len(creds) == 3 else ' and secret'} are missing. "
                                   f"Add them under Settings > API keys, or switch the mode to Demo")
            ex = self._weex(*creds, read_only=(mode == "dry_run"), wallet_includes_upnl=cfg["account"]["wallet_includes_upnl"])
            ex.load()
        self._live_prices(ex)
        k = self.vault.key("anthropic")
        if self.feed is None:
            self.feed = self._start_market(self.vault.key("coinalyze"))
        bot = core.Bot(cfg, ex, state_path, notify=notifier(cfg["alerts"]["ntfy_topic"], prof["name"], cfg["alerts"].get("app_url", "")), ask=ai.make_ask(k) if k else None,
                       ai_async=True, market=self.feed)
        if mode != "paper" and prof["can_bank"]:
            b = bot.S["bank"]
            info = ex.network_info(b["coin"], b["network"])
            if b["destination"] == "external" and not (info and info["withdraw"]):
                nets = ", ".join((info or {}).get("all") or []) or "none"
                bot.log("bank", f"{b['coin']} cannot be withdrawn on '{b['network']}' right now ({prof['name']} lists: {nets}). Profit will wait "
                                f"in the spot wallet and the transfer will keep retrying until the destination is fixed in Settings.", alert=True)
        self._score(bot, mode)
        self._watch_fills(mode, None if mode == "paper" else creds)
        bot.control = True            # the server hands status only to a signed-in session, so the full rules always travel
        if hasattr(ex, "wallet_includes_upnl"):
            ex.wallet_includes_upnl = bool(bot.S["account"].get("wallet_includes_upnl", False))
        self.cfg, self.mode, self.bot = cfg, mode, bot
        return bot

    def _watch_fills(self, mode, creds):
        """Starts (or stops) the watcher that wakes the bot about a second after an order fills. On WEEX only: demo fills happen in the bot."""
        if self.fills:
            self.fills.stop.set()
            self.fills = None
        if mode == "paper" or self._weex is not WeexExchange:
            return

        def connect():
            ex = self._weex(*creds, read_only=True)
            lend_markets(self._client(), ex.x)
            ex.load()
            return ex.x

        def could_fill():
            b = self.bot
            return bool(b and b.status and (b.orders or b.status.get("positions")))

        def wake():
            b = self.bot
            if b:
                b._orders_stale = b.nudge = True
                b.poke.set()
        self.fills = FillWatch(connect, could_fill, wake).start()

    def _score(self, bot, mode):
        """Signals go to the scorecard from here on, and the ones still in the bot's log are scored as well."""
        bot.on_signal = lambda t, symbol, d, px, name, kind, votes, of, at, sent, held=False: self.scorer.add(
            {**score.new(t, symbol, d, px, name, kind, votes, of, at, mode, sent), **({"held": True} if held else {})})
        pairs = {core._pair(s["symbol"]): s["symbol"] for s in bot.S["strategies"]}
        for ev in bot.st["events"]:
            try:
                g = score.parse(ev, lambda p: pairs.get(p) or (f"{p[:-4]}/USDT:USDT" if p.endswith("USDT") and len(p) > 4 else None))
                if g:
                    g["mode"] = mode
                    self.scorer.add(g)
            except Exception:
                pass
        if hasattr(self._paper_feed, "history"):
            self.scorer.start()

    def _live_prices(self, ex):
        """Starts the live prices (once) and lets this exchange use them. The bot works without them: it then asks for prices itself."""
        src = ex if hasattr(ex, "_quotes") else getattr(ex, "feed", None)
        ids = feed_ids(getattr(getattr(src, "x", None), "markets", None))
        if not ids or not hasattr(src, "_quotes") or self._make_prices is None:
            return
        try:
            if self.price_feed is None:
                self.price_feed = self._make_prices(ids).start()
            else:
                self.price_feed.ids = ids
            src._quotes().feed = self.price_feed
        except Exception as e:
            print(time.strftime("%H:%M:%S"), "live prices are off:", repr(e)[:200])

    # ---- what the control app asks for
    def live(self):
        """The small answer the app asks for every 2 seconds: prices, PNL and equity now, and when the bot last finished a check
        (the app fetches the whole status again when that has changed)."""
        bot, f = self.bot, self.price_feed
        if f:
            f.viewed = f.clock()
        if not (bot and bot.status):
            return {"time": None}
        st = bot.status
        v = core.live_view(st, f)
        keep = ("symbol", "side", "mark", "notional", "upnl", "x_equity")
        return {"time": st["time"], "fail": self.fail, **{k: v[k] for k in ("upnl", "equity", "account_leverage", "prices", "price_age") if k in v},
                **({"positions": [{k: p.get(k) for k in keep} for p in v["positions"]], "top": [{k: r[k] for k in ("symbol", "last", "change")} for r in v["top"]]} if v else {})}

    def status(self):
        bot = self.bot
        if bot and bot.status:
            st = bot.status
            if self.price_feed:
                self.price_feed.viewed = self.price_feed.clock()
            return {**st, **core.live_view(st, self.price_feed), **({"fail": self.fail} if self.fail else {})}
        return {"starting": True, "note": self.note, "mode": self.mode, "control": self.vault.has_password(), "time": time.time(),
                "exchange": EXCHANGES[self.exchange()]["name"]}

    def _why(self, e):
        """An exchange or network error in words for the app's screen."""
        why = str(e).replace("settings problems:\n  - ", "").replace("\n  - ", "; ")[:400]
        name = EXCHANGES[self.exchange()]["name"]
        if type(e).__name__ in ("NetworkError", "ExchangeNotAvailable", "RequestTimeout", "DDoSProtection", "ConnectionError", "URLError", "gaierror", "TimeoutError"):
            why = f"{name} cannot be reached (no internet connection, or {name} is not answering). Detail: " + why[:160]
        elif type(e).__name__ in ("PermissionDenied", "AuthenticationError"):
            why = (f"{name} refused the API key. Check the key, secret and passphrase under Settings > API keys, that the key "
                   f"has the Futures permission, and that the address on its allow-list is this computer's current public IPv4 address. Detail: " + why[:200])
        return why

    def report(self):
        """The fuller, read-only picture used to review the bot (see Bot.report). Falls back to the plain status."""
        bot = self.bot
        for _ in range(3):                                        # the bot's own thread may be writing: try again rather than fail
            try:
                if bot and bot.status:
                    return {**bot.report(), "version": __version__, "note": self.note, "fail": self.fail, "price_feed": self._price_note(),
                            "score": self.scorer.card(self.mode), "finder": self.finder_status()}
                break
            except RuntimeError:
                time.sleep(0.05)
        return self.status()

    def submit(self, name, args, wait=10.0):
        bot = self.bot
        if not bot:
            return {"ok": False, "msg": "the bot is not running yet: " + self.note}
        return bot.submit(name, args, wait)

    # ---- the main loop
    def serve(self):
        try:
            d = self.load_cfg()["dashboard"]
        except Exception:
            d = dict(core.DEFAULTS["dashboard"])                      # a broken config.toml must not hide the app that explains it
        self.server = dashboard.serve(self, d["host"], d["port"], d.get("session_hours", 168))
        return d

    def run(self):
        while not self.quit.is_set():
            self.restart.clear()
            if self._move:
                data, self._move = self._move, None
                try:
                    move.unpack(self.home, data)
                    self.scorer.load()
                except Exception as e:
                    print(time.strftime("%H:%M:%S"), "the move file could not be written:", repr(e)[:300])
            try:
                bot = self.build()
            except Exception as e:
                self.bot, self.note, self.fail = None, "cannot start: " + self._why(e), None
                print(time.strftime("%H:%M:%S"), self.note)
                self._wait(30)
                continue
            self.note, self.fail = "running", None
            next_step, failures = 0.0, 0
            while not (self.quit.is_set() or self.restart.is_set()):
                try:
                    if bot.drain():                                   # commands from the control app run here, between steps
                        next_step = min(next_step, time.time() + 0.5)     # and a check follows right after, so the screen shows what they did
                    if time.time() >= next_step or bot.nudge:         # nudge: a position changed on the exchange (an order filled)
                        bot.nudge = False
                        next_step = next_check(time.time(), self.cfg["poll_seconds"])
                        bot.step()
                        if getattr(bot, "yielded", False):            # the check stopped early to let a command run: finish it right after
                            next_step = time.time() + 1
                        failures = 0
                        if self.fail or self.note != "running":
                            self.note, self.fail = "running", None
                        hb = self.cfg["alerts"]["heartbeat_url"]
                        if hb:
                            try:
                                urllib.request.urlopen(hb, timeout=10).read()
                            except Exception:
                                pass
                except Exception as e:                                # network blips and exchange errors must not stop the guard
                    failures += 1
                    print(time.strftime("%H:%M:%S"), "error:", repr(e)[:300])
                    if failures >= 2:                                 # shown in the app, not only in bot.log: on the start screen until the
                        why = self._why(e) or type(e).__name__        # first check has worked, as a notice above the tabs after that
                        self.note = f"its checks are failing ({failures} in a row): {why}"
                        self.fail = {"n": failures, "msg": why, "t": time.time()}
                    if failures == 5 and bot.notify:
                        try:
                            bot.notify("error", f"The bot has failed {failures} checks in a row: {repr(e)[:200]}. The goal and floor are not being watched until this clears.")
                        except Exception:
                            pass
                bot.poke.wait(max(0.05, min(0.5, next_step - time.time())))      # a tap in the app or a fill ends the wait
                bot.poke.clear()
            try:
                bot.save()
            except Exception:
                pass
            self.bot, self.note, self.fail = None, "restarting", None
            if self._wipe:
                self._wipe = False
                try:
                    os.remove(self._state_path(self.mode))
                except OSError:
                    pass
        if self.fills:
            self.fills.stop.set()
        self.scorer.stop.set()
        self.scorer.wake.set()
        if self.feed:
            self.feed.stop.set()
        if self.server:
            self.server.shutdown()

    def _wait(self, seconds):
        end = time.time() + seconds
        while time.time() < end and not (self.quit.is_set() or self.restart.is_set()):
            time.sleep(0.5)

    def once(self):
        """One pass, for a quick check from a terminal. Starts no server."""
        bot = self.build()
        return bot.step()
