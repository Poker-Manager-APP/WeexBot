"""Start the bot.

    Double-click WeexBot.exe              (packaged program: icon by the clock, the app opens in your browser)
    python run.py                         (run with Python: same thing, in a terminal)
    python run.py --once                  (one pass, print the status, exit)

Everything is set up in the app itself: the password on first run, then API keys and the mode on the Rules tab.
A .env file in the settings folder is still read as a fallback for the keys.
"""
import argparse
import json
import os
import sys
import threading
import time
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from tb import desktop, update, __version__
from tb.app import App


def load_env(path):
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if v.strip():
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", help="settings folder (default: next to run.py, or %%LOCALAPPDATA%%\\ToobitBot for the packaged program)")
    ap.add_argument("--once", action="store_true", help="one pass, print the status, exit")
    ap.add_argument("--quiet", action="store_true", help="do not open the browser (used when starting with Windows)")
    ap.add_argument("--no-tray", action="store_true", help="no icon by the clock")
    ap.add_argument("--after-update", metavar="PID", help=argparse.SUPPRESS)        # started by the old version after a one-tap update
    ap.add_argument("--forget-password", action="store_true", help="forget the app password (keys are kept), then exit; create a new one in the app")
    ap.add_argument("--set-password", action="store_true", help="type a new app password here in the terminal (a server has no browser for it), then exit")
    a = ap.parse_args()
    home = desktop.home(a.home)
    os.makedirs(home, exist_ok=True)
    desktop.log_to_file(home)
    load_env(os.path.join(home, ".env"))
    app = App(home, desktop.resource("config.example.toml"))

    if a.set_password:
        import getpass
        while True:
            pw = getpass.getpass("New app password (10 or more characters, nothing shows while you type): ")
            if pw != getpass.getpass("The same password again: "):
                print("The two are not the same. Try again.")
                continue
            try:
                app.vault.set_password(pw)
            except ValueError as e:
                print(e)
                continue
            print("The app password is set.")
            return
    if a.forget_password:
        app.vault.clear_password()
        print("The app password was removed. Start the bot and create a new one in the app. Your keys were kept.")
        return
    if a.once:
        try:
            s = app.once()
        except Exception as e:
            sys.exit("cannot start: " + str(e))
        print(json.dumps({k: s[k] for k in ("mode", "equity", "base", "goal", "high", "floor", "account_leverage", "banked_total")}, indent=1))
        for e in s["events"][-10:]:
            print(time.strftime("%Y-%m-%d %H:%M", time.localtime(e["t"])), e["kind"], "-", e["msg"])
        return

    try:
        d = update.after_update(app.serve, a.after_update) if a.after_update else app.serve()
    except OSError:                                    # the port is taken: the bot is already running, so just show it
        port = 8787
        try:
            port = app.load_cfg()["dashboard"]["port"]
        except Exception:
            pass
        print("The bot is already running." + ("" if a.quiet else " Opening the app."))
        if not a.quiet:                                # started by Windows (sign-in or the start-with-Windows task): no window
            webbrowser.open(f"http://localhost:{port}/")
        return
    url = f"http://localhost:{d['port']}/"
    print(f"control app: {url}   settings folder: {home}")
    if not app.vault.has_password():
        print("First run: open the app on this computer and create your password.")
    if not app.vault.sealer.protected:
        print("Note: on this system the key file is protected by file permissions only (Windows encrypts it).")
    if d["host"] != "127.0.0.1":
        print("! The app is reachable from other devices over plain http. Keys and the mode can only be changed on this computer or over https.")
    try:
        app.awake = desktop.Awake(app._local().get("keep_awake"))    # keeps Windows from sleeping while the bot runs, when switched on
    except Exception:
        app.awake = None
    worker = threading.Thread(target=app.run, daemon=True)
    worker.start()
    update.tidy()
    if a.after_update or update.just_updated(home):
        print(f"updated: now running v{__version__}")

        def tell():
            for _ in range(120):                       # once the bot is running, say so on the phone
                if app.bot is not None:
                    app.submit("note", {"msg": f"updated: the bot is running v{__version__}", "alert": True}, wait=0)
                    return
                time.sleep(1)
        threading.Thread(target=tell, daemon=True).start()
    if not a.quiet and (desktop.frozen() or not app.vault.has_password()):
        webbrowser.open(url)
    desktop.refresh_autostart()
    if a.no_tray or not desktop.tray(url, app.quit.set, home, app.vault.clear_password):
        try:
            while worker.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    app.quit.set()
    worker.join(15)


if __name__ == "__main__":
    main()
