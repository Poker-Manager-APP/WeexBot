"""Security checks on the control app's server, over real HTTP on this machine. Run:  python tests/test_dashboard.py"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import dashboard, vault

PW = "correct-horse-battery"
SECRET_KEY = "sk-live-THISISTHEKEY-9f3a77c1"
ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


class FakeApp:
    """Stands in for the running bot. The vault is the real one."""

    def __init__(self):
        self.vault = vault.Vault(os.path.join(tempfile.mkdtemp(), "vault.bin"), sealer=vault.Plain(), env={})
        self.mode, self.got, self.applied, self.running = "paper", [], [], True
        self.topic, self.lan, self.changes, self.resets, self.ex = "", False, [], 0, "weex"

    def status(self):
        if not self.running:
            return {"starting": True, "note": "cannot start: no internet", "mode": self.mode, "control": True, "time": time.time()}
        return {"time": time.time(), "control": True, "equity": 1234.5, "mode": self.mode}

    def submit(self, name, args, wait=10.0):
        self.got.append((name, args))
        return {"ok": True, "msg": f"ran {name}"}

    def apply_key(self, kid):
        self.applied.append(kid)
        return "applied"

    def app_settings(self):
        return {"alerts": {"ntfy_topic": self.topic, "heartbeat_url": ""}, "fees": {"taker": 0.0005}, "poll_seconds": 30, "home_network": self.lan, "session_hours": 168, "port": 8787}

    def set_app_settings(self, ch):
        if "ntfy_topic" in ch and ch["ntfy_topic"] and len(ch["ntfy_topic"]) < 12:
            raise ValueError("the alert name must be 12 to 64 letters")
        self.topic = ch.get("ntfy_topic", self.topic)
        self.lan = ch.get("home_network", self.lan)
        self.changes.append(ch)
        return "changed"

    def test_alert(self):
        if not self.topic:
            raise ValueError("phone alerts are off: set them up first")
        raise OSError("no network in the test")

    installs = 0
    repo = ""

    def update_check(self):
        if not self.repo:
            raise ValueError("no update source set")
        return {"current": "2.23", "latest": "2.24", "newer": True, "notes": "", "repo": self.repo}

    def update_install(self):
        self.installs += 1
        return "v2.24 downloaded and checked"

    learned, bt = [], []

    def learn_url(self, url):
        self.learned.append(url)

    def backtest_status(self):
        return {"running": False, "result": {"days": 7.0} if self.bt else None}

    def backtest_start(self, sid, days, fields=None):
        if days not in (7, 14, 30):
            raise ValueError("pick 7, 14 or 30 days")
        self.bt.append((sid, days))
        return "backtest started"

    def reset_mode(self):
        self.resets += 1
        return "reset"

    def exchange_info(self):
        return {"exchange": self.ex, "exchanges": [{"id": "weex", "name": "WEEX", "keys": ["weex_key", "weex_secret", "weex_passphrase"], "can_bank": False, "current": True}]}

    def set_exchange(self, name):
        raise ValueError("the bot runs on WEEX only")

    def set_mode(self, mode):
        if mode not in ("paper", "dry_run", "live"):
            raise ValueError("mode must be paper, dry_run or live")
        if mode != "paper" and not self.vault.key("weex_key"):
            raise ValueError("add the WEEX API key, secret and passphrase first")
        self.mode = mode
        return f"mode set to {mode}"


clock = [1_000_000.0]
dashboard.time.sleep = lambda s: None                      # the sign-in delay is not what is being tested
app = FakeApp()
auth = dashboard.Auth(app.vault.check_password, app.vault.secret, session_hours=24, clock=lambda: clock[0])
srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.make_handler(app, auth))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
TUNNEL = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https", "Cf-Connecting-Ip": "203.0.113.9"}     # as a Cloudflare tunnel sends it
WIFI = {"Host": "192.168.1.50:8787"}                                                                              # phone on home Wi-Fi, plain http


def req(path, body=None, cookie=None, headers=None, raw=None):
    h = {"X-TB": "1"}
    h.update(headers or {})
    if cookie:
        h["Cookie"] = cookie
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    r = urllib.request.Request(base + path, data=data, headers={k: v for k, v in h.items() if v is not None})
    try:
        with urllib.request.urlopen(r, timeout=10) as f:
            return f.status, f.read(), f.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def J(b):
    return json.loads(b or b"{}")


# ---- pages and headers
c, body, h = req("/")
check("the app page is served with a strict content policy and cannot be framed",
      c == 200 and b"app.js" in body and "script-src" not in h["Content-Security-Policy"] and "default-src 'self'" in h["Content-Security-Policy"]
      and h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff")
check("script, style, manifest and icons are served", all(req(p)[0] == 200 for p in ("/app.js", "/app.css", "/manifest.json", "/icon-192.png", "/icon-512.png", "/apple-touch-icon.png")))
check("the page has no inline script the content policy would block", b"onclick=" not in req("/")[1] and b"<script>" not in req("/")[1])
check("unknown paths and path tricks get 404", req("/../run.py")[0] == 404 and req("/vault.bin")[0] == 404 and req("/api/nope")[0] == 404)

# ---- first run: creating the password
c, body, _ = req("/api/status")
check("first run: the app says a password must be created, and that this browser is on the bot's computer", c == 401 and J(body) == {"error": "setup", "needs_setup": True, "local": True})
check("first run, reached through a tunnel: not treated as the bot's computer", J(req("/api/status", headers=TUNNEL)[1])["local"] is False)
check("first run: the password cannot be created through a tunnel", req("/api/setup", {"password": PW}, headers=TUNNEL)[0] == 403 and not app.vault.has_password())
check("first run: nor from another device on the network", req("/api/setup", {"password": PW}, headers=WIFI)[0] == 403 and not app.vault.has_password())
check("first run: nor from another website's page", req("/api/setup", {"password": PW}, headers={"Origin": "https://evil.example"})[0] == 403)
check("first run: nothing else works before the password exists", req("/api/login", {"password": ""})[0] == 401 and req("/api/cmd", {"name": "pause"})[0] == 401
      and req("/api/keys/set", {"id": "anthropic", "value": SECRET_KEY})[0] == 401 and not app.got)
check("first run: a short password is refused", req("/api/setup", {"password": "short"})[0] == 400 and not app.vault.has_password())
c, body, h = req("/api/setup", {"password": PW})
cookie = (h.get("Set-Cookie") or "").split(";")[0]
check("first run: on the bot's computer the password is created and this browser is signed in", c == 200 and app.vault.has_password() and req("/api/status", cookie=cookie)[0] == 200)
check("the password can be created only once", req("/api/setup", {"password": "another-password-1"})[0] == 403 and app.vault.check_password(PW))
check("the password is stored as a salted hash, not as text", PW.encode() not in open(app.vault.path, "rb").read())

# ---- signed out
c, body, _ = req("/api/status")
check("status needs a session", c == 401 and "equity" not in J(body) and J(body).get("control") is True)
check("form description and key list need a session", req("/api/meta")[0] == 401 and req("/api/keys")[0] == 401)
check("commands need a session", req("/api/cmd", {"name": "pause"})[0] == 401 and not app.got)

# ---- sign-in
c, body, h = req("/api/login", {"password": "wrong"})
check("wrong password is refused and noted in the bot's log", c == 401 and h.get("Set-Cookie") is None and app.got[-1][0] == "note")
c, body, h = req("/api/login", {"password": PW})
ck = h.get("Set-Cookie") or ""
check("right password sets an HttpOnly, SameSite=Strict session cookie", c == 200 and "HttpOnly" in ck and "SameSite=Strict" in ck and "Max-Age=86400" in ck and "Secure" not in ck)
cookie = ck.split(";")[0]
c, body, h = req("/api/login", {"password": PW}, headers=TUNNEL)
check("behind an https tunnel the cookie is marked Secure", "Secure" in (h.get("Set-Cookie") or ""))
c, body, _ = req("/api/status", cookie=cookie)
check("signed in: status and form description are served", c == 200 and J(body)["equity"] == 1234.5 and "kinds" in J(req("/api/meta", cookie=cookie)[1]))

# ---- commands
app.got.clear()
c, body, _ = req("/api/cmd", {"name": "pause"}, cookie)
check("signed in: a command reaches the bot", c == 200 and J(body)["ok"] and app.got == [("pause", {})])
check("a command without the app's own header is refused", req("/api/cmd", {"name": "pause"}, cookie, headers={"X-TB": None})[0] == 403)
check("a command sent from another site's page is refused", req("/api/cmd", {"name": "pause"}, cookie, headers={"Origin": "https://evil.example"})[0] == 403)
host = base.split("//")[1]
check("the same command from the app's own origin is accepted", req("/api/cmd", {"name": "pause"}, cookie, headers={"Origin": "http://" + host})[0] == 200)
check("sign-in from another site's page is refused too", req("/api/login", {"password": PW}, headers={"Origin": "https://evil.example"})[0] == 403)
n = len(app.got)
check("commands outside the fixed list are refused", req("/api/cmd", {"name": "note", "args": {"msg": "x"}}, cookie)[0] == 400
      and req("/api/cmd", {"name": "__init__"}, cookie)[0] == 400 and req("/api/cmd", {"name": "pause", "args": [1]}, cookie)[0] == 400 and len(app.got) == n)
check("broken and oversized requests are refused", req("/api/cmd", raw=b"{not json", cookie=cookie)[0] == 400
      and req("/api/cmd", raw=b"[1,2]", cookie=cookie)[0] == 400 and req("/api/cmd", raw=b" " * 70000, cookie=cookie)[0] == 413)


def big_post(extra=""):
    """A 300 KB request sent in two parts over a plain socket. Returns what came back before the second part was sent, and the whole answer."""
    import socket
    host, port = base.split("//")[1].split(":")
    body = b" " * 300000
    s = socket.create_connection((host, int(port)), timeout=10)
    s.sendall(f"POST /api/cmd HTTP/1.1\r\nHost: {host}:{port}\r\nX-TB: 1\r\nCookie: {cookie}\r\nContent-Length: {len(body)}\r\n{extra}\r\n".encode() + body[:1000])
    s.settimeout(0.6)
    try:
        early = s.recv(200)
    except OSError:                                # nothing yet: the app is still reading
        early = b""
    s.settimeout(10)
    s.sendall(body[1000:])
    data = early
    while True:
        chunk = s.recv(65536)
        if not chunk:
            break
        data += chunk
    s.close()
    return early, data.split(b"\r\n")[0]


# Windows resets a connection that is closed with unread data in it, and the sender then never sees the answer.
# So the app reads a request it is going to refuse to its end first.
early, line = big_post()
check("an oversized request is read to its end before it is refused, so the answer arrives instead of a reset connection", early == b"" and b" 413 " in line, f"{early[:40]} {line}")
early, line = big_post("Origin: https://evil.example\r\n")
check("the same for a large request from another site's page", early == b"" and b" 403 " in line, f"{early[:40]} {line}")

# ---- changing the destination of banked money
n = len(app.got)
c, body, _ = req("/api/cmd", {"name": "settings_set", "args": {"bank": {"address": "AttackerWallet"}}}, cookie)
check("changing the withdrawal address asks for the password again", c == 403 and J(body).get("need_password") and len(app.got) == n)
c, body, _ = req("/api/cmd", {"name": "settings_set", "args": {"bank": {"address": "AttackerWallet"}}, "password": "guess"}, cookie)
check("a wrong password there is refused", c == 403 and len(app.got) == n)
c, body, _ = req("/api/cmd", {"name": "settings_set", "args": {"bank": {"address": "MyWallet"}}, "password": PW}, cookie)
check("with the password it goes through", c == 200 and app.got[-1] == ("settings_set", {"bank": {"address": "MyWallet"}}))
check("other rule changes need only the session", req("/api/cmd", {"name": "settings_set", "args": {"guard": {"goal_multiple": 2}}}, cookie)[0] == 200)

# ---- API keys
c, body, _ = req("/api/keys", cookie=cookie)
k = J(body)
check("key list: five keys (no Toobit keys), none set, editing allowed on the bot's own computer", c == 200 and [x["id"] for x in k["keys"]]
      == ["weex_key", "weex_secret", "weex_passphrase", "anthropic", "coinalyze"]
      and not any(x["set"] for x in k["keys"]) and k["can_edit"] is True)
check("key list names WEEX as the only exchange, with its three keys", k["exchange"] == "weex" and [e["id"] for e in k["exchanges"]] == ["weex"]
      and k["exchanges"][0]["keys"] == ["weex_key", "weex_secret", "weex_passphrase"])
check("key list reached over home Wi-Fi (plain http) says keys cannot be edited from there", J(req("/api/keys", cookie=cookie, headers=WIFI)[1])["can_edit"] is False)
check("saving a key needs the password again", req("/api/keys/set", {"id": "anthropic", "value": SECRET_KEY}, cookie)[0] == 403 and not app.vault.key("anthropic"))
c, body, _ = req("/api/keys/set", {"id": "anthropic", "value": SECRET_KEY, "password": PW}, cookie, headers=WIFI)
check("a key is not accepted over plain http, even with session and password", c == 403 and "plain http" in J(body)["error"] and not app.vault.key("anthropic"))
check("a key needs a session even on the bot's computer", req("/api/keys/set", {"id": "anthropic", "value": SECRET_KEY, "password": PW})[0] == 401)
c, body, _ = req("/api/keys/set", {"id": "anthropic", "value": "  " + SECRET_KEY + "\n", "password": PW}, cookie)
check("on the bot's computer, with the password, the key is saved and put to use", c == 200 and app.vault.key("anthropic") == SECRET_KEY and app.applied == ["anthropic"])
c, body, _ = req("/api/keys/set", {"id": "coinalyze", "value": "coinalyze-key-12345678", "password": PW}, cookie, headers=TUNNEL)
check("through the https tunnel a key is accepted too", c == 200 and app.vault.key("coinalyze") == "coinalyze-key-12345678")
everything = b"".join(req(p, cookie=cookie)[1] for p in ("/api/keys", "/api/status", "/api/meta", "/", "/api/report"))
c, body, _ = req("/api/report", cookie=cookie)
check("the review page answers a signed-in browser with the bot's picture", c == 200 and isinstance(J(body), dict), str(c))
check("on the bot's own computer it opens without a password (read-only, no keys in it)", req("/api/report")[0] == 200 and req("/review")[0] == 200
      and SECRET_KEY.encode() not in req("/review")[1])
check("through the tunnel or from another device it still needs the sign-in", req("/api/report", headers=TUNNEL)[0] == 401 and req("/review", headers=TUNNEL)[0] == 401
      and req("/api/report", headers=WIFI)[0] == 401 and req("/review", headers={"Host": "evil.example"})[0] == 401)
check("the review page changes nothing: a POST is not answered", req("/review", {"x": 1})[0] in (400, 403, 404, 405))
n_got = len(app.got)
c1, b1, _ = req("/api/cmd", {"name": "paper_reset"}, cookie)
c2, b2, _ = req("/api/cmd", {"name": "paper_wipe_everything"}, cookie)
check("the practice-balance reset is a command the app may send; a made-up one is refused before it reaches the bot",
      c1 == 200 and app.got[-1][0] == "paper_reset" and c2 != 200 and len(app.got) == n_got + 1, f"{c1} {c2} {app.got[-2:]}")
check("the review page is read-only: it does not answer a POST", req("/api/report", {"x": 1}, cookie)[0] in (400, 403, 404, 405), str(req("/api/report", {"x": 1}, cookie)[0]))
x = [q for q in J(req("/api/keys", cookie=cookie)[1])["keys"] if q["id"] == "anthropic"][0]
check("a saved key is never sent back: the app sees only that it is set and its last four characters",
      SECRET_KEY.encode() not in everything and x == {"id": "anthropic", "label": "Claude API key", "what": "for AI decision strategies", "set": True, "tail": "77c1", "where": "app"}, str(x))
check("things that are not keys are refused", req("/api/keys/set", {"id": "anthropic", "value": "short", "password": PW}, cookie)[0] == 400
      and req("/api/keys/set", {"id": "anthropic", "value": "has spaces inside it " * 3 + "\x00", "password": PW}, cookie)[0] == 400
      and req("/api/keys/set", {"id": "session_secret", "value": SECRET_KEY, "password": PW}, cookie)[0] == 400 and app.vault.key("anthropic") == SECRET_KEY)
c, body, _ = req("/api/keys/remove", {"id": "anthropic", "password": PW}, cookie)
check("a key can be removed", c == 200 and app.vault.key("anthropic") == "" and app.applied[-1] == "anthropic")

# ---- updates
check("checking for an update needs a session", req("/api/update")[0] == 401)
c, body, _ = req("/api/update", cookie=cookie)
check("with no update source set, the check says so", c == 200 and "no update source" in J(body)["error"], str(body))
app.repo = "someone/WeexBot"
check("with a source it reports the newer version", J(req("/api/update", cookie=cookie)[1])["latest"] == "2.24")
check("installing needs the password again", req("/api/update", {}, cookie)[0] == 403 and app.installs == 0)
check("installing is not accepted over plain http", req("/api/update", {"password": PW}, cookie, headers=WIFI)[0] == 403 and app.installs == 0)
check("installing is not accepted from another website", req("/api/update", {"password": PW}, cookie, headers={"Origin": "https://evil.example"})[0] == 403 and app.installs == 0)
# ---- backtest and the address the alert buttons open
from tb import dashboard as dash  # noqa: E402
c, body, _ = req("/")
page = (body if isinstance(body, str) else body.decode())
c2, body2, _ = req("/api/status", cookie=cookie)
check("the page carries the fingerprint of its files, and the status the same one, so a page from before an update can tell",
      c == 200 and f'data-page="{dash.PAGE}"' in page and len(dash.PAGE) == 12 and J(body2)["page"] == dash.PAGE, page[:80])
check("the fingerprint says nothing about the version to someone who is not signed in", "2." not in dash.PAGE and "version" not in page.lower())
check("a backtest needs a session", req("/api/backtest")[0] == 401 and req("/api/backtest", {"id": "a", "days": 7})[0] == 401 and not app.bt)
c, body, _ = req("/api/backtest", {"id": "s1", "days": 14}, cookie)
check("with one it starts, no password needed (it places nothing)", c == 200 and app.bt == [("s1", 14)] and J(req("/api/backtest", cookie=cookie)[1])["result"]["days"] == 7.0)
check("a wrong length is refused with the reason", req("/api/backtest", {"id": "s1", "days": 9}, cookie)[0] == 400)
req("/api/status", cookie=cookie)
check("opening the app on this computer does not set the alert address", app.learned == [])
req("/api/status", cookie=cookie, headers={**TUNNEL, "Host": "bot.example.com"})
check("opening it through the tunnel teaches the bot its address", app.learned == ["https://bot.example.com"])
req("/api/status", cookie=cookie, headers={**TUNNEL, "Host": "192.168.1.50:8787"})
check("an address that is not a web name is ignored", app.learned == ["https://bot.example.com"])
check("setting the alert address by hand needs the password", req("/api/app", {"app_url": "https://x.example.com"}, cookie, headers=TUNNEL)[0] == 403
      and not any("app_url" in ch for ch in app.changes))
c, body, _ = req("/api/app", {"daily_report": "08:00"}, cookie)
check("the daily report time needs no password", c == 200 and app.changes[-1] == {"daily_report": "08:00"})
c, body, _ = req("/api/app", {"boot_start": True}, cookie, headers=TUNNEL)
check("start with Windows cannot be turned on from away: Windows asks for the password at the computer", c == 403 and "computer itself" in J(body)["error"]
      and app.changes[-1] == {"daily_report": "08:00"})
c, body, _ = req("/api/app", {"boot_start": True}, cookie)
check("at the computer it can", c == 200 and app.changes[-1] == {"boot_start": True})
c, body, _ = req("/api/app", {"keep_awake": True}, cookie, headers=TUNNEL)
check("keep awake can be switched from anywhere", c == 200 and app.changes[-1] == {"keep_awake": True})
app.changes.clear()

c, body, _ = req("/api/update", {"password": PW}, cookie, headers=TUNNEL)
check("with the password, through the tunnel: installed", c == 200 and app.installs == 1 and "2.24" in J(body)["msg"])
check("changing the update source needs the password", req("/api/app", {"update_repo": "evil/bot"}, cookie)[0] == 403 and "update_repo" not in (app.changes[-1] if app.changes else {}))

# ---- mode
check("switching mode needs the password", req("/api/mode", {"mode": "dry_run"}, cookie)[0] == 403 and app.mode == "paper")
check("switching mode is not accepted over plain http", req("/api/mode", {"mode": "dry_run", "password": PW}, cookie, headers=WIFI)[0] == 403)
c, body, _ = req("/api/mode", {"mode": "dry_run", "password": PW}, cookie)
check("dry-run and live are refused until the WEEX key is saved", c == 400 and "WEEX API key" in J(body)["error"] and app.mode == "paper")
app.vault.set_key("weex_key", "weex-key-00000000001")
check("live needs the word LIVE typed", req("/api/mode", {"mode": "live", "password": PW}, cookie)[0] == 400 and app.mode == "paper")
check("with password and confirmation the mode changes", req("/api/mode", {"mode": "live", "password": PW, "confirm": "LIVE"}, cookie)[0] == 200 and app.mode == "live")
check("unknown modes are refused", req("/api/mode", {"mode": "yolo", "password": PW}, cookie)[0] == 400 and app.mode == "live")

# ---- exchange: WEEX only
check("switching exchange needs a session", req("/api/exchange", {"exchange": "toobit", "password": PW})[0] == 401 and app.ex == "weex")
c, body, _ = req("/api/exchange", {"exchange": "toobit", "password": PW}, cookie)
check("another exchange is refused: the bot runs on WEEX only", c == 400 and "WEEX only" in J(body)["error"] and app.ex == "weex")
app.mode = "paper"
c, body, _ = req("/api/keys/set", {"id": "weex_passphrase", "value": "Ab12x", "password": PW}, cookie)
check("the WEEX passphrase is saved like a key and never shown, not even its last characters", c == 200 and app.vault.key("weex_passphrase") == "Ab12x"
      and [q for q in J(req("/api/keys", cookie=cookie)[1])["keys"] if q["id"] == "weex_passphrase"][0]["tail"] == "" and b"Ab12x" not in req("/api/keys", cookie=cookie)[1])
app.mode, app.ex = "live", "toobit"

# ---- program settings (alerts, fees, access) and mode reset
check("program settings need a session to read or change", req("/api/app")[0] == 401 and req("/api/app", {"ntfy_topic": "toobit-abcdefgh1234"})[0] == 401 and not app.changes)
c, body, _ = req("/api/app", cookie=cookie)
check("signed in: program settings are served", c == 200 and J(body)["poll_seconds"] == 30 and J(body)["can_edit_access"] is True)
check("phone alerts can be set from any signed-in device, home Wi-Fi included", req("/api/app", {"ntfy_topic": "toobit-abcdefgh1234"}, cookie, headers=WIFI)[0] == 200 and app.topic == "toobit-abcdefgh1234")
check("a bad alert name is refused with the reason", req("/api/app", {"ntfy_topic": "short"}, cookie)[0] == 400 and app.topic == "toobit-abcdefgh1234")
check("fields that are not program settings are ignored", req("/api/app", {"ntfy_topic": "toobit-abcdefgh1234", "mode": "live", "password_hash": "x"}, cookie)[0] == 200 and set(app.changes[-1]) == {"ntfy_topic"})
c, body, _ = req("/api/alert-test", {}, cookie)
check("a test alert that cannot be delivered says so instead of claiming success", c == 502 and "could not be reached" in J(body)["error"])
check("opening the app to the home network needs the password", req("/api/app", {"home_network": True}, cookie)[0] == 403 and app.lan is False)
check("and cannot be switched from the home network itself", req("/api/app", {"home_network": True, "password": PW}, cookie, headers=WIFI)[0] == 403 and app.lan is False)
check("with the password, on the bot's computer, it is switched", req("/api/app", {"home_network": True, "password": PW}, cookie)[0] == 200 and app.lan is True)
check("moving the app to another port needs the password too", req("/api/app", {"port": 9000}, cookie)[0] == 403)
check("resetting a mode needs the password and a private channel", req("/api/reset-mode", {}, cookie)[0] == 403 and req("/api/reset-mode", {"password": PW}, cookie, headers=WIFI)[0] == 403 and app.resets == 0)
check("with the password the mode is reset", req("/api/reset-mode", {"password": PW}, cookie)[0] == 200 and app.resets == 1)

# ---- the bot not running
app.running = False
c, body, _ = req("/api/status", cookie=cookie)
check("when the bot cannot start, the app is still served and says why", c == 200 and J(body)["starting"] and "no internet" in J(body)["note"])
app.running = True

# ---- sessions
bad = cookie[:-1] + ("0" if cookie[-1] != "0" else "1")
check("a tampered cookie is refused", req("/api/status", cookie=bad)[0] == 401)
exp, nonce, sig = cookie.split("=", 1)[1].split(".")
check("a cookie with a pushed-back expiry is refused", req("/api/status", cookie=f"tb={int(exp) + 99999}.{nonce}.{sig}")[0] == 401)
clock[0] += 25 * 3600
check("the session ends after its lifetime", req("/api/status", cookie=cookie)[0] == 401)
cookie = (req("/api/login", {"password": PW})[2].get("Set-Cookie") or "").split(";")[0]
check("signing in again works", req("/api/status", cookie=cookie)[0] == 200)
req("/api/cmd", {"name": "logout_all"}, cookie)
check("'sign out every device' ends existing sessions", req("/api/status", cookie=cookie)[0] == 401)
c, body, h = req("/api/logout", {})
check("sign out clears the cookie", c == 200 and "Max-Age=0" in (h.get("Set-Cookie") or ""))

# ---- changing the password
cookie = (req("/api/login", {"password": PW})[2].get("Set-Cookie") or "").split(";")[0]
other = (req("/api/login", {"password": PW})[2].get("Set-Cookie") or "").split(";")[0]
check("changing the password needs the current one", req("/api/password", {"old": "nope", "new": "brand-new-password-2"}, cookie)[0] == 403 and app.vault.check_password(PW))
check("a short new password is refused", req("/api/password", {"old": PW, "new": "short"}, cookie)[0] == 400 and app.vault.check_password(PW))
c, body, h = req("/api/password", {"old": PW, "new": "brand-new-password-2"}, cookie)
mine = (h.get("Set-Cookie") or "").split(";")[0]
check("the password changes; this device stays signed in, every other session ends",
      c == 200 and app.vault.check_password("brand-new-password-2") and not app.vault.check_password(PW)
      and req("/api/status", cookie=mine)[0] == 200 and req("/api/status", cookie=other)[0] == 401)
PW = "brand-new-password-2"

# ---- lockout
for _ in range(5):
    last = req("/api/login", {"password": "nope"})
check("the fifth wrong password locks sign-in", last[0] == 401 and J(last[1])["locked"] >= 299)
check("while locked even the right password is refused", req("/api/login", {"password": PW})[0] == 429)
check("while locked, password-confirmed changes are refused as well", req("/api/keys/set", {"id": "anthropic", "value": SECRET_KEY, "password": PW}, mine)[0] == 429)
clock[0] += 301
check("after the lock the right password works again", req("/api/login", {"password": PW})[0] == 200)
for _ in range(5):
    req("/api/login", {"password": "nope"})
req("/api/login", {"password": PW})
clock[0] += 301
last = req("/api/login", {"password": "nope"})
check("each further wrong try doubles the lock", J(last[1])["locked"] >= 599, str(J(last[1])))

# ---- the vault file itself
class Xor(vault.Plain):
    """A stand-in for Windows encryption: enough to show that everything written goes through the sealer."""
    protected = True

    def seal(self, data):
        return b"XOR1" + bytes(b ^ 0x5A for b in data)

    def open(self, data):
        return bytes(b ^ 0x5A for b in data[4:])


path = os.path.join(tempfile.mkdtemp(), "vault.bin")
v = vault.Vault(path, sealer=Xor(), env={"COINALYZE_API_KEY": "from-env-file-1234567", "ANTHROPIC_API_KEY": "env-claude-key-00001"})
v.set_password(PW)
v.set_key("weex_secret", SECRET_KEY)
v.set_key("anthropic", "app-claude-key-00002")
raw = open(path, "rb").read()
check("the vault file holds no readable key or password once sealed", SECRET_KEY.encode() not in raw and PW.encode() not in raw and b"weex_secret" not in raw)
v2 = vault.Vault(path, sealer=Xor(), env={})
check("the vault reopens with the same keys, password and session secret", v2.key("weex_secret") == SECRET_KEY and v2.check_password(PW) and v2.secret() == v.secret())
check("a key saved in the app wins over the .env file; the .env file fills in what the app does not have",
      v.key("anthropic") == "app-claude-key-00002" and v.key("coinalyze") == "from-env-file-1234567"
      and {x["id"]: x["where"] for x in v.describe()} == {"weex_key": "", "weex_secret": "app", "weex_passphrase": "",
                                                          "anthropic": "app", "coinalyze": ".env file"})
old = os.path.join(tempfile.mkdtemp(), "vault.bin")
with open(old, "wb") as f:
    f.write(Xor().seal(json.dumps({"keys": {"toobit_key": "old-toobit-key-123456", "weex_key": "weex-key-1234567890"}, "password": None, "session_secret": "ab"}).encode()))
v3 = vault.Vault(old, sealer=Xor(), env={})
check("Toobit keys saved by an older version are deleted from the key file; the WEEX key stays", "toobit_key" not in v3.d["keys"]
      and v3.key("weex_key") == "weex-key-1234567890" and b"old-toobit-key" not in Xor().open(open(old, "rb").read()))
try:
    vault.Vault(path, sealer=vault.Plain(), env={})
    check("a vault file sealed another way is refused, not misread", False)
except OSError:
    check("a vault file sealed another way is refused, not misread", True)
envonly = vault.Vault(os.path.join(tempfile.mkdtemp(), "v.bin"), sealer=vault.Plain(), env={"DASHBOARD_PASSWORD": "env-password-123"})
check("an old DASHBOARD_PASSWORD in the .env file still signs you in", envonly.has_password() and envonly.check_password("env-password-123") and not envonly.check_password("x"))

if sys.platform == "win32":
    d = vault.Dpapi()
    sealed = d.seal(SECRET_KEY.encode())
    check("Windows encryption: a round trip returns the key, and the sealed bytes do not contain it", d.open(sealed) == SECRET_KEY.encode() and SECRET_KEY.encode() not in sealed)
    check("on Windows the vault uses Windows encryption by default", vault.default_sealer().protected is True)
else:
    print("SKIP Windows encryption round trip (runs only on Windows)")

sys.exit(0 if ok else 1)
