"""Desktop conveniences for running as a double-click program: where the settings live, the icon by the clock,
starting with Windows, and a log file in place of a console window."""
import os
import sys
import webbrowser

APP = "ToobitBot"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def frozen():
    """True when running as the packaged program (.exe), False when run with Python."""
    return bool(getattr(sys, "frozen", False))


def resource(*parts):
    """Path of a file shipped with the program. Works inside the packaged program too."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def home(arg=None):
    """The settings folder. Packaged program: %LOCALAPPDATA%\\ToobitBot. Run with Python: the project folder."""
    if arg:
        return os.path.abspath(arg)
    if os.environ.get("TOOBIT_BOT_HOME"):
        return os.path.abspath(os.environ["TOOBIT_BOT_HOME"])
    if frozen():
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), APP)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def log_to_file(folder):
    """The packaged program has no console window, so what would be printed goes to bot.log in the settings folder."""
    if not frozen():
        return
    path = os.path.join(folder, "bot.log")
    try:
        if os.path.exists(path) and os.path.getsize(path) > 5_000_000:
            os.replace(path, path + ".old")
    except OSError:
        pass
    sys.stdout = sys.stderr = open(path, "a", buffering=1, encoding="utf-8")


def autostart(enable=None):
    """Reads (enable=None) or sets whether the packaged program starts when you sign in to Windows."""
    if sys.platform != "win32" or not frozen():
        return False
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        if enable is None:
            try:
                winreg.QueryValueEx(k, APP)
                return True
            except FileNotFoundError:
                return False
        if enable:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, f'"{sys.executable}" --quiet')
        else:
            try:
                winreg.DeleteValue(k, APP)
            except FileNotFoundError:
                pass
        return bool(enable)


def refresh_autostart():
    """After an upgrade the program may sit in a new folder: keep "Start with Windows" pointing at the copy that is running."""
    if sys.platform != "win32" or not frozen():
        return
    try:
        import winreg
        want = f'"{sys.executable}" --quiet'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            try:
                current = winreg.QueryValueEx(k, APP)[0]
            except FileNotFoundError:
                return                                             # "Start with Windows" is off: leave it off
            if current != want:
                winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, want)
    except OSError:
        pass


def tray(url, on_quit, folder, on_reset_password=None):
    """Icon by the clock with Open / Settings folder / Start with Windows / Quit. Blocks until Quit.
    Returns False when the icon cannot be shown (the tray library is missing), so the caller can carry on without it."""
    try:
        import pystray
        from PIL import Image
        image = Image.open(resource("tb", "web", "icon-192.png"))
    except Exception:
        return False

    def quit_(icon, item):
        on_quit()
        icon.stop()

    def open_folder(icon, item):
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            webbrowser.open("file://" + folder)

    items = [pystray.MenuItem("Open the app", lambda icon, item: webbrowser.open(url), default=True),
             pystray.MenuItem("Open the settings folder", open_folder)]
    if sys.platform == "win32" and frozen():
        items.append(pystray.MenuItem("Start with Windows", lambda icon, item: autostart(not autostart()), checked=lambda item: autostart()))
    if on_reset_password:                                          # being at this computer is the proof of ownership
        def reset(icon, item):
            on_reset_password()
            webbrowser.open(url)
        items.append(pystray.MenuItem("Forgot the app password: create a new one", reset))
    items.append(pystray.MenuItem("Quit (stops the bot)", quit_))
    try:
        pystray.Icon(APP, image, "Trading bot", pystray.Menu(*items)).run()
    except Exception:
        return False
    return True
