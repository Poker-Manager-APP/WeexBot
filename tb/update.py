"""One-tap update: the program checks the GitHub repository set in the app for a newer release, downloads its
WeexBot.exe, checks it against the release's SHA-256 file, and replaces itself.

How the swap works on Windows: a running .exe cannot overwrite itself. So the new file is saved next to the settings,
a small batch file is written that waits for this program to close, copies the new file over the old one and starts
it again with the same arguments, and then this program closes. Orders already on the exchange stay there while it
restarts (about half a minute).

Only the packaged program (WeexBot.exe) updates itself. Run with Python, it says to unzip the new version instead.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

from . import __version__

API = "https://api.github.com/repos/{repo}/releases/latest"
EXE, SUM = "WeexBot.exe", "WeexBot.exe.sha256"
DEFAULT_REPO = "Poker-Manager-APP/WeexBot"     # where new versions are published; Settings > Program version can name another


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
        rel = json.loads(get(API.format(repo=repo)))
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


def install(repo, home, get=_get, launch=None, exe_path=None, pid=None, args=None):
    """Downloads and checks the new WeexBot.exe, writes the swap script and starts it. The caller then closes the program.
    Returns the version being installed. Raises ValueError with the reason when nothing was changed."""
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
    got = hashlib.sha256(data).hexdigest()
    if not re.fullmatch(r"[0-9a-f]{64}", want) or got != want:
        raise ValueError("the downloaded file does not match the release's SHA-256 checksum: nothing was changed")
    folder = os.path.join(home, "update")
    os.makedirs(folder, exist_ok=True)
    new = os.path.join(folder, "WeexBot_new.exe")
    with open(new, "wb") as f:
        f.write(data)
    pid = pid or os.getpid()
    argv = " ".join(f'"{a}"' for a in (args if args is not None else sys.argv[1:]) if a != "--update-done")
    log = os.path.join(folder, "update.log")
    bat = os.path.join(folder, "swap.bat")
    with open(bat, "w", encoding="ascii", errors="replace", newline="\r\n") as f:
        f.write("\n".join([
            "@echo off",
            f'echo %date% %time% waiting for the bot to close > "{log}"',
            ":wait",
            f'tasklist /FI "PID eq {pid}" 2>NUL | find "{pid}" >NUL',
            "if not errorlevel 1 (timeout /t 1 /nobreak >NUL & goto wait)",
            "set n=0",
            ":copy",
            f'copy /y "{new}" "{exe_path}" >> "{log}" 2>&1',
            "if errorlevel 1 (set /a n+=1 & timeout /t 2 /nobreak >NUL & if %n% LSS 15 goto copy)",
            f'echo %date% %time% starting the new version >> "{log}"',
            f'start "" "{exe_path}" --quiet {argv}',
            f'del "{new}"',
            "",
        ]))
    (launch or _launch)(bat)
    return info["latest"]


def _launch(bat):
    flags = 0x08000000 | 0x00000008 if sys.platform == "win32" else 0         # no window, detached from this program
    subprocess.Popen(["cmd", "/c", bat], creationflags=flags, close_fds=True)


def close_soon(app, seconds=3.0):
    """Closes the whole program a moment after the answer has gone back to the phone."""
    import threading

    def bye():
        time.sleep(seconds)
        app.quit.set()
        try:
            if app.bot:
                app.bot.save()
        except Exception:
            pass
        time.sleep(1.0)
        os._exit(0)
    threading.Thread(target=bye, daemon=True).start()
