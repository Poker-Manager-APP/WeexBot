"""The cloud server version: moving the bot to another computer without its secrets, and updates on a server.
Run:  python tests/test_cloud.py"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tb import core, move, update, vault
from tb.app import App

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


BTC = "BTC/USDT:USDT"


class Feed:
    def __init__(self, exchange="weex"):
        pass

    def closed_candles(self, sym, tf, limit=300):
        step = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}.get(tf, 3600)
        last = int(time.time() // step) * step
        return [((last - (limit - k) * step) * 1000, 100.0, 5.0) for k in range(limit)]

    def last_price(self, sym):
        return 100.0

    def contract_size(self, sym):
        return 0.001

    def has_symbol(self, sym):
        return True


from tb.exchange import PaperExchange


class Weex(PaperExchange):                              # a stand-in for the live account: same code path as LIVE, no network
    def __init__(self, key, secret, passphrase, read_only=True, wallet_includes_upnl=False):
        super().__init__(Feed(), start_usdt=500.0, name="WEEX", can_bank=False)


def program(port=None, mode="live", keys=True):
    app = App(tempfile.mkdtemp(), os.path.join(ROOT, "config.example.toml"), env={}, sealer=vault.Plain(), make_paper_feed=Feed, make_weex=Weex, start_market=lambda k: None)
    with open(os.path.join(app.home, "local.json"), "w") as f:
        json.dump({"mode": mode, "port": port, "alerts": {"ntfy_topic": "secret-topic-123", "app_url": "https://old.example.com"}, "fees": {"taker": 0.0006}, "keep_awake": True}
                  if mode == "live" else {"port": port}, f)
    if keys:
        for k, v in (("weex_key", "WKEY-abcdefgh"), ("weex_secret", "WSECRET-abcdefgh"), ("weex_passphrase", "WPHRASE")):
            app.vault.set_key(k, v)
    app.vault.set_password("old-password-123" if keys else "new-password-123")
    threading.Thread(target=app.run, daemon=True).start()
    return app


def until(f, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if f():
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


import tb.app as appmod
sent = []
appmod.notifier = lambda *a, **k: (lambda *x: sent.append(x))        # no real alerts from a test
# ---- 1. out of one computer, into another
old, new = program(18801), program(18802, "paper", keys=False)
check("both run", until(lambda: old.bot.status and new.bot.status), str((old.note, new.note)))
fields = {**core.KIND_INFO["signal_ladder"]["presets"][0]["fields"], "kind": "signal_ladder", "name": "Moved ladder", "symbol": BTC}
check("the old one has a strategy and an alert", old.submit("strategy_add", {"fields": fields})["ok"] and old.submit("palert_add", {"kind": "price", "symbol": BTC, "value": 150})["ok"])
from tb import score
old.scorer.add(score.new(time.time() - 60, BTC, 1, 100.0, mode="live"))
f = old.move_out()
text = json.dumps(f)
check("no key, no password and no session secret in the file", not any(x in text for x in ("WKEY", "WSECRET", "WPHRASE", "old-password", old.vault.secret())) and "vault.bin" not in f["files"])
check("the old bot is off and stays off", old.bot.S["off"] is True and json.load(open(old._state_path("live")))["settings"]["off"] is True)
check("the file says off as well", f["files"]["state_weex_live.json"]["settings"]["off"] is True)
check("what belongs to one computer stays there", set(f["files"]["local.json"]) <= {"mode", "alerts", "fees", "poll_seconds", "update_repo"} and "app_url" not in f["files"]["local.json"]["alerts"])
f = json.loads(text)
f["files"]["state_weex_live.json"]["settings"]["off"] = False           # even if someone edits it
msg = new.move_in(f)
check("the answer says what comes next", " strategies and everything" in msg and "WEEX keys" in msg and "only when the other one is off" in msg, msg)
check("without keys it waits and says so", until(lambda: "missing" in new.note), new.note)
check("the earlier files are kept", any(x.startswith("backup-") for x in os.listdir(new.home)))
for k, v in (("weex_key", "NKEY-abcdefgh"), ("weex_secret", "NSECRET-abcdefgh"), ("weex_passphrase", "NPHRASE")):
    new.vault.set_key(k, v)
    new.apply_key(k)
check("with keys it starts in the same mode", until(lambda: new.bot and new.bot.status and new.mode == "live"), new.note)
check("strategies, alerts, fees and the scorecard came along", [s["name"] for s in new.bot.S["strategies"]] == [s["name"] for s in old.bot.S["strategies"]] and new.bot.st["palerts"][0]["value"] == 150
      and new.cfg["fees"]["taker"] == 0.0006 and new.scorer.card("live")["n"] == 1 and new.cfg["alerts"]["ntfy_topic"] == "secret-topic-123")
check("it is off until someone turns it on", new.bot.S["off"] is True and new.bot.status["off"])
check("its own port and password stay", new._local()["port"] == 18802 and "keep_awake" not in new._local() and new.vault.check_password("new-password-123"))
check("and it can be turned on", new.submit("bot_on", {})["ok"])

good = move.pack(old.home, "1.0")
for what, bad in (("not a move file", {"a": 1}), ("a file with a stranger in it", {**good, "files": {**good["files"], "vault.bin": "x"}}), ("a path", {**good, "files": {"../run.py": "x"}}),
                  ("damaged settings", {**good, "files": {"state_weex_live.json": {"settings": {"account": {}}}}}), ("a wrong mode", {**good, "files": {"local.json": {"mode": "x"}}}),
                  ("a broken config.toml", {**good, "files": {"config.toml": "a = ["}}), ("nothing", None)):
    try:
        new.move_in(bad)
        check(f"refused: {what}", False)
    except ValueError as e:
        check(f"refused: {what}", True)

# ---- 2. over the web: password, size, sign-in
from tb import dashboard
srv = dashboard.serve(new, "127.0.0.1", 18803)
import http.cookiejar
web = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def post(path, body):
    try:
        r = web.open(urllib.request.Request("http://127.0.0.1:18803" + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "X-TB": "1"}))
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


big = {**good, "files": {**good["files"], "signals.json": [{**score.new(k, BTC, 1, 1.0), "id": str(k), "pad": "x" * 200, "done": True} for k in range(400)] + [{"id": "damaged"}]}}
check("not signed in: a large file is not even read", post("/api/move/in", {"file": big, "password": "new-password-123"})[0] in (401, 413))
check("signed out: no file", post("/api/move/out", {"password": "new-password-123"})[0] == 401)
post("/api/login", {"password": "new-password-123"})
check("signed in, but the password is asked again", post("/api/move/out", {})[0] == 403 and post("/api/move/in", {"file": good})[0] == 403)
was = new.bot
r = post("/api/move/in", {"file": big, "password": "new-password-123"})
check("a large file is taken", r[0] == 200 and r[1]["ok"], str(r)[:200])
check("other requests keep their small limit", post("/api/cmd", {"name": "pause", "args": {"x": "y" * 70000}})[0] == 413)
until(lambda: new.bot and new.bot is not was and new.bot.status)
r = post("/api/move/out", {"password": "new-password-123"})
check("and a file comes out", r[0] == 200 and r[1]["file"]["kind"] == "weexbot-move", str(r)[:300])
srv.shutdown()
old.quit.set()
new.quit.set()

# ---- 3. updates on a server (not on Windows: it has links and a venv folder of its own kind)
if sys.platform != "win32":
    box = tempfile.mkdtemp()
    home = os.path.join(box, "data")
    os.makedirs(home)
    os.makedirs(os.path.join(box, "app", "1.0", "tb"))
    with open(os.path.join(box, "app", "1.0", "requirements.txt"), "w") as f:
        f.write("ccxt==4.5.94\n")
    os.symlink(os.path.join(box, "app", "1.0"), os.path.join(box, "current"))
    os.makedirs(os.path.join(box, "venv", "bin"))
    os.symlink(sys.executable, os.path.join(box, "venv", "bin", "python"))

    def tarball(version, broken=False, reqs="ccxt==4.5.94\n", evil=None):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as t:
            def put(name, text):
                i = tarfile.TarInfo(name)
                i.size = len(text.encode())
                t.addfile(i, io.BytesIO(text.encode()))
            put("WeexBot/tb/__init__.py", f'__version__ = "{version}"\n')
            put("WeexBot/tb/app.py", "raise RuntimeError('broken')\n" if broken else "x = 1\n")
            put("WeexBot/requirements.txt", reqs)
            if evil:
                put(evil, "bad")
        return out.getvalue()

    def github(version, tar, sha=None):
        def get(url, timeout=0):
            if url.endswith("/releases/latest"):
                return json.dumps({"tag_name": "v" + version, "assets": [{"name": n, "browser_download_url": "x/" + n} for n in (update.TAR, update.TARSUM)]}).encode()
            return (sha or hashlib.sha256(tar).hexdigest()).encode() if url.endswith("sha256") else tar
        return get

    ran = []

    def run(cmd, **k):
        ran.append(cmd)
        if "pip" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.run(cmd, **k)

    def attempt(get):
        try:
            return update.install_managed("o/r", home, box, get=get, run=run)
        except ValueError as e:
            return "refused: " + str(e)

    cur = lambda: os.path.basename(os.path.realpath(os.path.join(box, "current")))
    t = tarball("99.1")
    r = attempt(github("99.1", t, sha="0" * 64))
    check("a wrong checksum: refused, nothing changed", "checksum" in r and cur() == "1.0", r)
    r = attempt(github("99.1", tarball("99.1", broken=True)))
    check("a version that does not load here: refused, nothing changed", "does not start" in r and cur() == "1.0" and os.listdir(os.path.join(box, "app")) == ["1.0"], r)
    r = attempt(github("99.1", tarball("99.1", evil="../../evil.txt")))
    check("a file that would land elsewhere: refused", r.startswith("refused") and cur() == "1.0" and not os.path.exists(os.path.join(os.path.dirname(box), "evil.txt")), r)
    r = attempt(github("99.1", tarball("98.0")))
    check("a file with another version inside: refused", "does not start" in r and cur() == "1.0", r)
    ran.clear()
    r = attempt(github("99.1", t))
    check("a good one is switched to", r == "99.1" and cur() == "99.1" and not any("pip" in c for c in ran), str(r))
    r = attempt(github("99.2", tarball("99.2", reqs="ccxt==9.9\n")))
    check("new parts are installed first", r == "99.2" and any("pip" in c for c in ran) and cur() == "99.2")
    check("only the version before it is kept", sorted(os.listdir(os.path.join(box, "app"))) == ["99.1", "99.2"], str(os.listdir(os.path.join(box, "app"))))
    check("the new version says so once", open(os.path.join(home, "update", "done")).read() == "99.2" and update.just_updated(home) is False and not os.path.exists(os.path.join(home, "update", "done")))
    os.environ["WEEXBOT_ROOT"] = box
    check("the button is there on a server", update.managed() == box and update.can_update())
    del os.environ["WEEXBOT_ROOT"]
    check("and not when run with Python by hand", update.managed() is None and not update.can_update())

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
