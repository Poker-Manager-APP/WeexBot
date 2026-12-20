"""One-tap update: the program checks the GitHub repository set in the app for a newer release, downloads its
WeexBot.exe, checks it against the release's SHA-256 file, and replaces itself.

How the swap works on Windows (v2.26): Windows lets a running program's file be renamed, though not overwritten. So:
  1. WeexBot.exe (this program, still running) is renamed to WeexBot.exe.old, in the same folder;
  2. the new version is copied in as WeexBot.exe;
  3. the new version is started with --after-update <this program's process id>;
  4. this program closes. The new one waits for it to let go of the app's port (and ends it after 30 seconds if
     it is still there), then starts as usual, deletes WeexBot.exe.old and sends an alert that it is running.
No script and no window are involved. If step 2 fails, the old file is put back and nothing has changed.
Orders already on the exchange stay there while it restarts (a few seconds).

Only the packaged program (WeexBot.exe) updates itself. Run with Python, it says to unzip the new version instead.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

from . import __version__

API = "/repos/{repo}/releases/latest"
EXE, SUM = "WeexBot.exe", "WeexBot.exe.sha256"
DEFAULT_REPO = "Poker-Manager-APP/WeexBot"     # where new versions are published; Settings > Program version can name another


def _api():
    return os.environ.get("WEEXBOT_UPDATE_API", "https://api.github.com").rstrip("/")     # a stand-in server only for the build's own test


def _ver(tag):
    """'v2.23' / '2.23.1' -> (2, 23, 1). Unreadable -> ()."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", str(tag or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def valid_repo(repo):
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,39}/[A-Za-z0-9_.-]{1,100}", repo or ""))


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "WeexBot-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def check(repo, get=_get):
    """What the latest release offers: {"current", "latest", "newer", "notes", "exe", "sum"}. Raises ValueError with the reason."""
    if not valid_repo(repo):
        raise ValueError("no update source set: add the GitHub repository (owner/name) under Settings > Program version")
    try:
        rel = json.loads(get(_api() + API.format(repo=repo)))
    except Exception as e:
        raise ValueError(f"could not reach GitHub for {repo}: {type(e).__name__}: {str(e)[:120]}")
    assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets") or []}
    latest = str(rel.get("tag_name") or "")
    if not _ver(latest):
        raise ValueError(f"the latest release of {repo} has no version number")
    return {"current": __version__, "latest": latest.lstrip("v"), "newer": _ver(latest) > _ver(__version__),
            "notes": str(rel.get("body") or "")[:2000], "exe": assets.get(EXE), "sum": assets.get(SUM)}


def frozen():
    return bool(getattr(sys, "frozen", False))


def _args(args):
    """This program's own arguments, without an earlier --after-update and its number."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a == "--after-update":
            skip = True
            continue
        if a != "--quiet":
            out.append(a)
    return out


def install(repo, home, get=_get, launch=None, exe_path=None, pid=None, args=None, rename=os.replace, copy=shutil.copyfile):
    """Downloads and checks the new WeexBot.exe, swaps the files and starts the new version. The caller then closes
    this program (close_soon). Returns the version being installed. Raises ValueError with the reason when nothing changed."""
    exe_path = exe_path or (sys.executable if frozen() else None)
    if not exe_path:
        raise ValueError("only the packaged program updates itself. Run with Python: unzip the new version and start it again")
    info = check(repo, get)
    if not info["newer"]:
        raise ValueError(f"you already have the latest version ({__version__})")
    if not info["exe"] or not info["sum"]:
        raise ValueError(f"release {info['latest']} has no {EXE} with its {SUM} file attached")
    data = get(info["exe"], timeout=300)
    want = (get(info["sum"]).decode("ascii", "replace").split() or [""])[0].strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", want) or hashlib.sha256(data).hexdigest() != want:
        raise ValueError("the downloaded file does not match the release's SHA-256 checksum: nothing was changed")
    folder = os.path.join(home, "update")
    os.makedirs(folder, exist_ok=True)
    new = os.path.join(folder, "WeexBot_new.exe")
    with open(new, "wb") as f:
        f.write(data)
    old = exe_path + ".old"
    try:
        if os.path.exists(old):
            os.remove(old)                                     # left from the update before this one
    except OSError:
        pass
    try:
        rename(exe_path, old)                                  # a running program's file may be renamed on Windows
    except OSError as e:
        raise ValueError(f"the program file could not be set aside ({type(e).__name__}: {e}): nothing was changed")
    try:
        copy(new, exe_path)
    except OSError as e:
        try:
            rename(old, exe_path)                              # put the running version back where it was
        except OSError:
            pass
        raise ValueError(f"the new version could not be copied in ({type(e).__name__}: {e}): nothing was changed")
    try:
        os.remove(new)
    except OSError:
        pass
    pid = pid or os.getpid()
    (launch or _launch)([exe_path, "--quiet", "--after-update", str(pid)] + _args(args if args is not None else sys.argv[1:]))
    return info["latest"]


def _launch(argv):
    """Starts the new version on its own, with no window, and with a clean environment: a packaged program started
    from another packaged program must not reuse that one's unpacked files (PyInstaller's own variables)."""
    env = {k: v for k, v in os.environ.items() if not (k.startswith("_PYI") or k.startswith("_MEIPASS"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(argv, env=env, creationflags=flags, close_fds=True, cwd=os.path.dirname(argv[0]) or None)


UPDATED = 3     # exit code of the old copy after an update. Not 0 on purpose: when the bot was started by the "start when Windows
                # starts" task, Windows treats it as a stop that needs a restart and starts the program again a minute later.
                # If the new copy is already running, that start sees the port taken and closes; if not, it is the new copy.


def close_soon(app, seconds=3.0):
    """Closes the whole program a moment after the answer has gone back to the phone, whatever else is still running."""
    def bye():
        time.sleep(seconds)
        threading.Timer(6.0, lambda: os._exit(UPDATED)).start()  # if saving hangs, close anyway
        app.quit.set()
        try:
            if app.bot:
                app.bot.save()
        except Exception:
            pass
        time.sleep(0.5)
        os._exit(UPDATED)
    threading.Thread(target=bye, daemon=True).start()


def after_update(serve, old_pid, kill=None, wait=time.sleep, clock=time.monotonic):
    """The new version's first start: wait for the old one to let go of the app's port, ending it after 30 seconds
    if it is still there. Returns whatever serve() returns; raises its OSError if the port never frees (90 s)."""
    start, killed = clock(), False
    while True:
        try:
            return serve()
        except OSError:
            if clock() - start > 90:
                raise
            if not killed and clock() - start > 30 and old_pid:
                killed = True
                try:
                    (kill or _kill)(int(old_pid))
                except Exception:
                    pass
            wait(1.0)


def _kill(pid):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
    else:
        os.kill(pid, 15)


def tidy(exe_path=None):
    """Deletes WeexBot.exe.old once the old version has closed. Runs on a background thread at start; harmless if absent."""
    exe_path = exe_path or (sys.executable if frozen() else None)
    if not exe_path:
        return
    old = exe_path + ".old"

    def go():
        for _ in range(30):
            if not os.path.exists(old):
                return
            try:
                os.remove(old)
                return
            except OSError:
                time.sleep(2)
    threading.Thread(target=go, daemon=True).start()
