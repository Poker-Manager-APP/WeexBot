"""The control app's server: one small web app for phone and desktop.

First run: the app asks you to create its password. That can only be done on the computer that runs the bot.
After that the app does everything: pause, close positions, cash out, strategies, money rules, API keys, mode.

How it is protected
  - sign-in with the password; five wrong tries lock sign-in for 5 minutes, doubling up to an hour
  - the session is a signed, expiring cookie (HttpOnly, SameSite=Strict, Secure when reached over https)
  - every change must come from the app's own page (same-origin check plus a custom header), never from another site
  - API keys, the mode, the password and the destination of banked money ask for the password again
  - API keys, the mode and the exchange can be changed only on the bot's own computer or over https, never over plain http
  - keys are write-only: the app can set or remove one and is shown only its last four characters
  - commands are a fixed list; each one runs on the bot's own thread and passes the same checks as config.toml
  - by default the server listens on this computer only (127.0.0.1); reach it from outside through an https tunnel
"""
import hashlib
import hmac
import gzip
import json
import sys
import socket
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import core, move

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC = {"/": ("app.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"), "/manifest.json": ("manifest.json", "application/manifest+json"),
          "/icon-192.png": ("icon-192.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png"),
          "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png")}
COMMANDS = {"hand_ladder", "bot_off", "bot_on", "advisor_on", "advisor_off", "pause", "resume", "close", "close_all", "cash_out", "strategy_set", "strategy_add", "strategy_delete",
            "strategy_reset_score", "strategy_copy", "settings_set", "change_cancel", "logout_all", "coin_on", "coin_off", "coin_rule", "paper_reset",
            "order", "order_cancel", "palert_add", "palert_del"}
BANK_KEYS = {"destination", "coin", "network", "address"}
FORWARDED = ("X-Forwarded-For", "X-Forwarded-Proto", "X-Forwarded-Host", "X-Real-Ip", "Forwarded", "Cf-Connecting-Ip", "Cf-Ray")
MAX_BODY = 64 * 1024
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


def _page_tag():
    """A short fingerprint of the page's own files. It is written into the page and sent with the status: when the two differ,
    the page on the screen is from before an update, and it reloads itself."""
    h = hashlib.sha256()
    for name in ("app.html", "app.js", "app.css"):
        with open(os.path.join(WEB, name), "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:12]


PAGE = _page_tag()
NOT_HERE = "For this, open the app on the computer that runs the bot, or through its https address. It is not accepted over plain http."


class Auth:
    """Sessions and the wrong-password lock. `check` is the function that knows the password."""

    def __init__(self, check, secret_fn, session_hours=168, clock=time.time):
        self._check, self.secret_fn, self.ttl, self.clock = check, secret_fn, float(session_hours) * 3600, clock
        self.fails, self.locked_until, self._lock = 0, 0.0, threading.Lock()

    def locked(self):
        return max(0.0, self.locked_until - self.clock())

    def check(self, pw):
        with self._lock:
            if self.clock() < self.locked_until:
                return False
            ok = bool(self._check(str(pw if pw is not None else "")))
            if ok:
                self.fails = 0
            else:
                self.fails += 1
                if self.fails >= 5:
                    self.locked_until = self.clock() + min(3600, 300 * 2 ** (self.fails - 5))
            return ok

    def _sig(self, body):
        return hmac.new(self.secret_fn().encode(), body.encode(), hashlib.sha256).hexdigest()

    def issue(self):
        body = f"{int(self.clock() + self.ttl)}.{secrets.token_hex(8)}"
        return f"{body}.{self._sig(body)}"

    def valid(self, token):
        parts = str(token or "").split(".")
        if len(parts) != 3 or not parts[0].isdigit():
            return False
        return hmac.compare_digest(parts[2], self._sig(f"{parts[0]}.{parts[1]}")) and int(parts[0]) > self.clock()


def needs_password(name, args):
    """Changing where banked money goes asks for the password again, even inside a signed-in session."""
    return name == "settings_set" and bool(BANK_KEYS & set((args.get("bank") or {})))


def make_handler(app, auth):
    vault = app.vault

    class H(BaseHTTPRequestHandler):
        server_version, sys_version = "tb", ""

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype, extra=()):
            self.send_response(code)
            for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                         ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                         ("Content-Security-Policy", CSP)) + tuple(extra):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj, extra=()):
            body = json.dumps(obj).encode()
            if len(body) > 2000 and "gzip" in (self.headers.get("Accept-Encoding") or "").lower():     # the status is about 80 KB, 12 KB packed
                body, extra = gzip.compress(body, 5), tuple(extra) + (("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding"))
            self._send(code, body, "application/json", extra)

        def _token(self):
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "tb":
                    return v
            return ""

        def _authed(self):
            return vault.has_password() and auth.valid(self._token())

        def _own_page(self):
            """A change must come from this app's own page: same origin, plus a header other sites cannot send."""
            if self.headers.get("X-TB") != "1":
                return False
            origin = self.headers.get("Origin")
            return not origin or urlparse(origin).netloc == (self.headers.get("Host") or "")

        def _local(self):
            """True only for a browser on the bot's own computer talking to it directly (not through a tunnel or proxy)."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return (self.client_address[0] in ("127.0.0.1", "::1") and host in ("localhost", "127.0.0.1", "::1")
                    and not any(self.headers.get(h) for h in FORWARDED))

        def _private(self):
            """A channel a key may travel over: the bot's own computer, or https."""
            return self._local() or (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

        def _cookie(self, value, age):
            secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
            return ("Set-Cookie", f"tb={value}; Path=/; Max-Age={int(age)}; HttpOnly; SameSite=Strict{secure}")

        def _signin(self):
            if not vault.has_password():
                return self._json(401, {"error": "setup", "needs_setup": True, "local": self._local()})
            return self._json(401, {"error": "sign in", "control": True, "locked": int(auth.locked())})

        def _again(self, pw):
            """Password check for a sensitive change. Returns True, or sends the refusal and returns False."""
            if auth.check(pw):
                return True
            if auth.locked():
                self._json(429, {"error": "too many wrong passwords; sign-in is locked for a while", "locked": int(auth.locked())})
            else:
                self._json(403, {"error": "wrong password" if pw else "enter your app password to confirm", "need_password": True})
            return False

        def do_GET(self):
            path = urlparse(self.path).path
            if path in STATIC:
                name, ctype = STATIC[path]
                with open(os.path.join(WEB, name), "rb") as f:
                    body = f.read()
                return self._send(200, body.replace(b'data-page=""', f'data-page="{PAGE}"'.encode(), 1) if path == "/" else body, ctype)
            if path not in ("/api/status", "/api/live", "/api/meta", "/api/keys", "/api/app", "/api/report", "/review", "/api/update", "/api/backtest",
                            "/api/finder", "/api/score", "/api/candles"):
                return self._json(404, {"error": "not found"})
            if path in ("/api/report", "/review") and self._local():   # the review page: read-only, no keys in it, and without a password
                return self._json(200, app.report() if hasattr(app, "report") else app.status())   # only for a browser on the bot's own computer
            if not self._authed():
                return self._signin()
            host = (self.headers.get("Host") or "").strip().lower()
            if (path == "/api/status" and not self._local() and (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"
                    and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host) and hasattr(app, "learn_url")):
                app.learn_url("https://" + host)                  # where the buttons on phone alerts should open the app
            if path == "/api/live":                               # every 2 seconds while the app is open: prices, PNL and equity now
                return self._json(200, {**(app.live() if hasattr(app, "live") else {"time": None}), "page": PAGE})
            if path == "/api/meta":
                return self._json(200, core.meta())
            if path in ("/api/report", "/review"):                # elsewhere the review page needs the same sign-in as everything else
                return self._json(200, app.report() if hasattr(app, "report") else app.status())
            if path == "/api/backtest":
                return self._json(200, app.backtest_status() if hasattr(app, "backtest_status") else {})
            if path == "/api/candles":
                q = parse_qs(urlparse(self.path).query)
                try:
                    return self._json(200, app.candles((q.get("symbol") or [""])[0], (q.get("tf") or ["15m"])[0]))
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                except Exception as e:
                    return self._json(502, {"error": f"the candles could not be read ({type(e).__name__}): {str(e)[:120]}"})
            if path == "/api/finder":
                return self._json(200, app.finder_status())
            if path == "/api/score":
                return self._json(200, app.scorer.card(app.mode))
            if path == "/api/update":
                try:
                    return self._json(200, app.update_check())
                except ValueError as e:
                    return self._json(200, {"error": str(e), "current": getattr(app, "version", "")})
            if path == "/api/app":
                try:
                    return self._json(200, dict(app.app_settings(), can_edit_access=self._private()))
                except Exception as e:
                    return self._json(200, {"error": str(e)[:300]})
            if path == "/api/keys":
                return self._json(200, {"keys": vault.describe(), "encrypted": vault.sealer.protected, "can_edit": self._private(), "mode": app.mode,
                                        **app.exchange_info()})
            self._json(200, {**app.status(), "page": PAGE})

        def _drain(self, n, cap=2 * 1024 * 1024, seconds=3.0):
            """Reads and throws away a request body the app is about to refuse. Without this the connection is closed with the body
            still unread, and Windows then resets it: the sender sees "connection was forcibly closed" and never gets the answer."""
            left, end = min(max(n, 0), cap), time.monotonic() + seconds
            try:
                self.connection.settimeout(seconds)
                while left > 0 and time.monotonic() < end:
                    chunk = self.rfile.read(min(65536, left))
                    if not chunk:
                        break
                    left -= len(chunk)
            except (OSError, ValueError):
                pass
            self.close_connection = True

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._json(400, {"error": "bad request"})
            if not self._own_page():
                self._drain(n)
                return self._json(403, {"error": "request refused"})
            try:
                if not 0 <= n <= (move.MAX_BYTES if path == "/api/move/in" and self._authed() else MAX_BODY):
                    self._drain(n)
                    return self._json(413, {"error": "request too large"})
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "bad request"})

            if path == "/api/setup":                              # first run: create the app password, on the bot's computer only
                if vault.has_password():
                    return self._json(403, {"error": "the password is already set"})
                if not self._local():
                    return self._json(403, {"error": "Create the password on the computer that runs the bot: open http://localhost there."})
                try:
                    vault.set_password(body.get("password", ""))
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                return self._json(200, {"ok": True}, (self._cookie(auth.issue(), auth.ttl),))
            if not vault.has_password():
                return self._signin()
            if path == "/api/login":
                if auth.locked():
                    return self._json(429, {"error": f"too many wrong passwords. Try again in {int(auth.locked() // 60) + 1} min", "locked": int(auth.locked())})
                time.sleep(0.4)
                if auth.check(body.get("password", "")):
                    return self._json(200, {"ok": True}, (self._cookie(auth.issue(), auth.ttl),))
                app.submit("note", {"msg": f"wrong password at sign-in ({auth.fails} in a row)", "alert": auth.fails >= 5}, wait=0)
                return self._json(401, {"error": "wrong password", "locked": int(auth.locked())})
            if path == "/api/logout":
                return self._json(200, {"ok": True}, (self._cookie("", 0),))
            if path not in ("/api/cmd", "/api/keys/set", "/api/keys/remove", "/api/mode", "/api/password", "/api/app", "/api/alert-test", "/api/reset-mode",
                            "/api/exchange", "/api/update", "/api/backtest", "/api/finder", "/api/score", "/api/move/out", "/api/move/in"):
                return self._json(404, {"error": "not found"})
            if not self._authed():
                return self._signin()

            if path == "/api/cmd":
                name, args = body.get("name"), body.get("args") or {}
                if name not in COMMANDS or not isinstance(args, dict):
                    return self._json(400, {"error": "unknown command"})
                if needs_password(name, args) and not self._again(body.get("password", "")):
                    return
                if name == "logout_all":
                    vault.rotate_secret()
                    return self._json(200, {"ok": True, "msg": "every device was signed out"})
                return self._json(200, app.submit(name, args))

            if path == "/api/backtest":                           # reads past candles and runs on the practice exchange: places nothing
                try:
                    return self._json(200, {"ok": True, "msg": app.backtest_start(str(body.get("id") or ""), body.get("days") or 0, body.get("fields"))})
                except (ValueError, TypeError) as e:
                    return self._json(400, {"error": str(e)})

            if path == "/api/finder":                             # the same: past candles on the practice exchange
                try:
                    return self._json(200, {"ok": True, "msg": app.finder_stop() if body.get("stop") else app.finder_start(str(body.get("id") or ""), body.get("days") or 0)})
                except (ValueError, TypeError) as e:
                    return self._json(400, {"error": str(e)})
            if path == "/api/score":                              # start the scorecard again from nothing
                if body.get("clear") is not True:
                    return self._json(400, {"error": "nothing to do"})
                app.scorer.clear()
                return self._json(200, {"ok": True, "msg": "the scorecard starts again from now"})

            if path == "/api/alert-test":
                try:
                    return self._json(200, {"ok": True, "msg": app.test_alert()})
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                except Exception as e:
                    return self._json(502, {"error": f"the alert service could not be reached ({type(e).__name__})"})
            if path == "/api/app":
                allowed = {"ntfy_topic", "heartbeat_url", "app_url", "daily_report", "fees", "poll_seconds", "home_network", "session_hours", "port", "update_repo",
                           "keep_awake", "boot_start"}
                ch = {k: v for k, v in body.items() if k in allowed}
                if ch.get("boot_start") and not self._local():          # Windows asks for the account password in a window on that computer
                    return self._json(403, {"error": "turn this on at the computer itself: Windows asks for your Windows password there"})
                if "home_network" in ch or "port" in ch or "update_repo" in ch or "app_url" in ch:   # who can reach the app, where updates come from: private channel and password
                    if not self._private():
                        return self._json(403, {"error": NOT_HERE})
                    if not self._again(body.get("password", "")):
                        return
                try:
                    msg = app.set_app_settings(ch)
                except ValueError as e:
                    return self._json(400, {"error": str(e).replace("settings problems:\n  - ", "")})
                app.submit("note", {"msg": "program settings changed in the app: " + msg}, wait=0)
                return self._json(200, {"ok": True, "msg": msg})

            if path == "/api/password":                           # changing the password signs every device out; this one is signed back in
                if not self._again(body.get("old", "")):
                    return
                try:
                    vault.set_password(body.get("new", ""))
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                app.submit("note", {"msg": "the app password was changed", "alert": True}, wait=0)
                return self._json(200, {"ok": True, "msg": "password changed; other devices were signed out"}, (self._cookie(auth.issue(), auth.ttl),))

            if not self._private():                               # keys and the mode never travel over plain http
                return self._json(403, {"error": NOT_HERE})
            if not self._again(body.get("password", "")):
                return
            if path == "/api/update":                             # install the newer version: downloads it, then the program restarts
                try:
                    msg = app.update_install()
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                return self._json(200, {"ok": True, "msg": msg})
            if path in ("/api/move/out", "/api/move/in"):        # to another computer, or from one: no keys and no password are in the file
                try:
                    if path.endswith("out"):
                        return self._json(200, {"ok": True, "file": app.move_out()})
                    return self._json(200, {"ok": True, "msg": app.move_in(body.get("file"))})
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
            if path == "/api/reset-mode":
                msg = app.reset_mode()
                app.submit("note", {"msg": "mode reset to defaults from the app", "alert": True}, wait=0)
                return self._json(200, {"ok": True, "msg": msg})
            try:
                if path == "/api/mode":
                    mode = body.get("mode")
                    if mode == "live" and body.get("confirm") != "LIVE":
                        return self._json(400, {"error": "type LIVE to confirm trading with real funds"})
                    msg = app.set_mode(mode)
                    app.submit("note", {"msg": f"mode change requested from the app: {mode}", "alert": True}, wait=0)
                elif path == "/api/exchange":
                    name = body.get("exchange")
                    app.submit("note", {"msg": f"exchange change requested from the app: {str(name)[:20]}", "alert": True}, wait=0)
                    msg = app.set_exchange(name)
                else:
                    kid = body.get("id")
                    if path == "/api/keys/set":
                        vault.set_key(kid, body.get("value", ""))
                    else:
                        vault.remove_key(kid)
                    msg = f"{'saved' if path.endswith('set') else 'removed'}: " + app.apply_key(kid)
                    app.submit("note", {"msg": f"API key {'saved' if path.endswith('set') else 'removed'} in the app: {kid}", "alert": True}, wait=0)
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            self._json(200, {"ok": True, "msg": msg})

    return H


class _Server(ThreadingHTTPServer):
    """On Windows a plain server may bind a port another program already holds (SO_REUSEADDR works differently there),
    so a second copy of the bot, or a new version started during an update, would run beside the first. Here the port
    is taken exclusively: a second copy gets "port in use" and the update waits for the old version to let go."""
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(app, host, port, session_hours=168):
    """Starts the server on a background thread and returns it."""
    auth = Auth(app.vault.check_password, app.vault.secret, session_hours)
    srv = _Server((host, int(port)), make_handler(app, auth))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
