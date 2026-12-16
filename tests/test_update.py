"""One-tap update: the release check, the download and checksum, the swap script, and the app settings around it.
Nothing is downloaded and nothing is started: GitHub and the launch are stand-ins. Run:  python tests/test_update.py"""
import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import update, __version__  # noqa: E402
from tb.app import App  # noqa: E402
from tb import vault  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


NEW = b"MZ new program " * 1000
SHA = hashlib.sha256(NEW).hexdigest()


def github(tag="v9.1", exe=NEW, sha=SHA, assets=True, fail=False):
    asked = []

    def get(url, timeout=20):
        asked.append(url)
        if fail:
            raise OSError("no route")
        if url.endswith("/releases/latest"):
            a = [{"name": "WeexBot.exe", "browser_download_url": "https://dl/WeexBot.exe"},
                 {"name": "WeexBot.exe.sha256", "browser_download_url": "https://dl/WeexBot.exe.sha256"}] if assets else []
            return json.dumps({"tag_name": tag, "body": "what changed", "assets": a}).encode()
        if url.endswith(".sha256"):
            return (sha + "  WeexBot.exe").encode()
        if url.endswith("WeexBot.exe"):
            return exe
        raise AssertionError(url)
    get.asked = asked
    return get


# ---- the check
check("the program knows its version", update._ver(__version__) >= (2, 24))
check("versions compare as numbers", update._ver("v2.10") > update._ver("2.9") and update._ver("v2.23") == (2, 23) and update._ver("latest") == ())
r = update.check("me/WeexBot", github())
check("a newer release is found, with its notes and files", r["newer"] and r["latest"] == "9.1" and r["notes"] == "what changed" and r["exe"] and r["sum"])
check("the same version is not newer", update.check("me/WeexBot", github(tag="v" + __version__))["newer"] is False)
check("an older release is not newer", update.check("me/WeexBot", github(tag="v1.0"))["newer"] is False)
for repo, get, why in (("", github(), "no update source"), ("not a repo", github(), "no update source"), ("me/WeexBot", github(fail=True), "could not reach GitHub"),
                       ("me/WeexBot", github(tag="nightly"), "no version number")):
    try:
        update.check(repo, get)
        check(f"refused: {why}", False)
    except ValueError as e:
        check(f"refused: {why}", why in str(e), str(e))

# ---- the install: the running file is set aside, the new one copied in and started with --after-update
home = tempfile.mkdtemp()
exe = os.path.join(home, "dist", "WeexBot.exe")
os.makedirs(os.path.dirname(exe))
open(exe, "wb").write(b"old program")
started = []
v = update.install("me/WeexBot", home, github(), launch=started.append, exe_path=exe, pid=4242, args=["--quiet", "--home", r"C:\Users\D\bot", "--after-update", "77"])
check("install: the running file is renamed WeexBot.exe.old and the checked new one takes its name",
      v == "9.1" and open(exe, "rb").read() == NEW and open(exe + ".old", "rb").read() == b"old program"
      and not os.path.exists(os.path.join(home, "update", "WeexBot_new.exe")))
check("the new version is started with this program's id and the same arguments (no script, no window)",
      started == [[exe, "--quiet", "--after-update", "4242", "--home", r"C:\Users\D\bot"]], str(started))
open(exe, "wb").write(b"old program")
os.remove(exe + ".old")
for get, why in ((github(sha="0" * 64), "does not match"), (github(exe=NEW + b"x"), "does not match"), (github(sha="junk"), "does not match"),
                 (github(assets=False), "has no WeexBot.exe"), (github(tag="v" + __version__), "already have the latest")):
    started.clear()
    try:
        update.install("me/WeexBot", home, get, launch=started.append, exe_path=exe, pid=1)
        check(f"install refused: {why}", False)
    except ValueError as e:
        check(f"install refused, nothing started or changed: {why}", why in str(e) and not started and open(exe, "rb").read() == b"old program"
              and not os.path.exists(exe + ".old"), str(e))


def no_copy(a, b):
    raise PermissionError("in use")


started.clear()
try:
    update.install("me/WeexBot", home, github(), launch=started.append, exe_path=exe, pid=1, copy=no_copy)
    check("if the new file cannot be copied in, the old one is put back", False)
except ValueError as e:
    check("if the new file cannot be copied in, the old one is put back and nothing starts", "nothing was changed" in str(e) and not started
          and open(exe, "rb").read() == b"old program" and not os.path.exists(exe + ".old"), str(e))
try:
    update.install("me/WeexBot", home, github(), launch=started.append)
    check("run with Python, the program does not try to replace itself", False)
except ValueError as e:
    check("run with Python, the program does not try to replace itself", "only the packaged program" in str(e))

# ---- the new version's first start
t, killed, tries = [0.0], [], []


def serve():
    tries.append(t[0])
    if t[0] < 35:
        raise OSError("port in use")
    return {"port": 8787}


def tick(s):
    t[0] += s


r = update.after_update(serve, "4242", kill=killed.append, wait=tick, clock=lambda: t[0])
check("after an update: it waits for the old version to let go of the port, ends it after 30 s, then starts",
      r == {"port": 8787} and killed == [4242] and 30 < t[0] < 40, f"{killed} {t[0]}")
t[0], killed = [0.0][0], []
t = [0.0]
r = update.after_update(lambda: {"port": 1}, "4242", kill=killed.append, wait=tick, clock=lambda: t[0])
check("when the port is already free it starts at once and ends nothing", r == {"port": 1} and killed == [])
t = [0.0]


def never():
    raise OSError("taken")


try:
    update.after_update(never, "1", kill=lambda p: None, wait=tick, clock=lambda: t[0])
    check("a port that never frees gives up after 90 s", False)
except OSError:
    check("a port that never frees gives up after 90 s", 90 < t[0] < 93)
src = open(os.path.join(ROOT, "run.py")).read()
check("the program reads --after-update and announces the new version once the bot runs", "--after-update" in src and "update.after_update(app.serve" in src
      and "update.tidy()" in src and '"alert": True' in src)

# ---- the update source in the app's settings
app = App(tempfile.mkdtemp(), os.path.join(ROOT, "config.example.toml"), env={}, sealer=vault.Plain())
a = app.app_settings()
check("Settings shows the version, the source and whether this copy can update itself", a["version"] == __version__ and a["update_repo"] == update.DEFAULT_REPO and a["can_update"] is False)
msg = app.set_app_settings({"update_repo": "https://github.com/me/WeexBot/"})
check("a pasted GitHub address is accepted as owner/name and remembered", app.app_settings()["update_repo"] == "me/WeexBot" and "update source me/WeexBot" in msg)
try:
    app.set_app_settings({"update_repo": "me/../../evil x"})
    check("a source that is not owner/name is refused", False)
except ValueError as e:
    check("a source that is not owner/name is refused", "owner/name" in str(e) and app.app_settings()["update_repo"] == "me/WeexBot")

# ---- the program itself starts and serves its page (catches a start-up error before it reaches the build)
import socket  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
import urllib.request  # noqa: E402
sk = socket.socket()
sk.bind(("127.0.0.1", 0))
port = sk.getsockname()[1]
sk.close()
h2 = tempfile.mkdtemp()
with open(os.path.join(h2, "local.json"), "w") as f:
    json.dump({"dashboard": {"port": port}}, f)
proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "run.py"), "--quiet", "--no-tray", "--home", h2], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
code, body = None, b""
for _ in range(60):
    if proc.poll() is not None:
        break
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/review", timeout=3) as r:
            code, body = r.status, r.read()
        break
    except Exception:
        time.sleep(0.5)
proc.kill()
out = proc.communicate()[0].decode("utf-8", "replace")
check("the program starts and its review page answers on this computer without a password", code == 200 and b"{" in body[:5], out[-600:])

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
