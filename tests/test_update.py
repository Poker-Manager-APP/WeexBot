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

# ---- the install
home = tempfile.mkdtemp()
exe = os.path.join(home, "dist", "WeexBot.exe")
os.makedirs(os.path.dirname(exe))
open(exe, "wb").write(b"old program")
started = []
v = update.install("me/WeexBot", home, github(), launch=started.append, exe_path=exe, pid=4242, args=["--home", r"C:\Users\D\bot"])
bat = os.path.join(home, "update", "swap.bat")
text = open(bat).read()
check("install: the new file is downloaded, checked and saved next to the settings; the running program is not touched yet",
      v == "9.1" and open(os.path.join(home, "update", "WeexBot_new.exe"), "rb").read() == NEW and open(exe, "rb").read() == b"old program")
check("the swap script waits for this program to close, copies the new file over it, and starts it with the same arguments",
      'PID eq 4242' in text and f'copy /y "{os.path.join(home, "update", "WeexBot_new.exe")}" "{exe}"' in text
      and f'start "" "{exe}" --quiet "--home" "C:\\Users\\D\\bot"' in text and started == [bat])
check("the swap script uses Windows line endings", b"\r\n" in open(bat, "rb").read())
for get, why in ((github(sha="0" * 64), "does not match"), (github(exe=NEW + b"x"), "does not match"), (github(sha="junk"), "does not match"),
                 (github(assets=False), "has no WeexBot.exe"), (github(tag="v" + __version__), "already have the latest")):
    started.clear()
    os.remove(bat)
    try:
        update.install("me/WeexBot", home, get, launch=started.append, exe_path=exe, pid=1)
        check(f"install refused: {why}", False)
    except ValueError as e:
        check(f"install refused, nothing started: {why}", why in str(e) and not started and not os.path.exists(bat) and open(exe, "rb").read() == b"old program", str(e))
    open(bat, "w").close()
try:
    update.install("me/WeexBot", home, github(), launch=started.append)
    check("run with Python, the program does not try to replace itself", False)
except ValueError as e:
    check("run with Python, the program does not try to replace itself", "only the packaged program" in str(e))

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

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
