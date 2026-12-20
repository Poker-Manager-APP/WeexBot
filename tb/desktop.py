"""Desktop conveniences for running as a double-click program: where the settings live, the icon by the clock,
starting with Windows, and a log file in place of a console window."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from xml.sax.saxutils import escape

APP = "ToobitBot"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
TASK = "WeexBot"                                 # the Task Scheduler task that starts the bot when Windows starts
NO_WINDOW = 0x08000000                           # CREATE_NO_WINDOW
NEW_CONSOLE = 0x00000010                         # CREATE_NEW_CONSOLE

TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Starts the trading bot (WeexBot) when Windows starts, before anyone signs in.</Description></RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled><Delay>PT1M</Delay></BootTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{user}</UserId><LogonType>Password</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec><Command>{exe}</Command><Arguments>--quiet --no-tray</Arguments><WorkingDirectory>{folder}</WorkingDirectory></Exec></Actions>
</Task>
"""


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


def windows_user():
    """This Windows account as DOMAIN\\name (the computer's name for a local or Microsoft account)."""
    return f"{os.environ.get('USERDOMAIN') or os.environ.get('COMPUTERNAME') or '.'}\\{os.environ.get('USERNAME') or ''}"


def task_xml(exe, user):
    """The task: at boot (one minute in), as this Windows account, whether or not anyone is signed in, never stopped for
    running long or for running on battery, restarted a minute after a crash, one copy at a time."""
    import ntpath
    return TASK_XML.format(exe=escape(exe), user=escape(user), folder=escape(ntpath.dirname(exe)))


def boot_task(enable=None, run=subprocess.run, popen=subprocess.Popen):
    """Reads (enable=None) or sets "Start when Windows starts". Turning it on writes the task and opens a window where
    Windows itself asks for this account's Windows password: a task that runs before sign-in needs it, and Windows keeps
    it. The bot never sees it. Returns True / False, or "asked" when that window was opened."""
    if sys.platform != "win32" or not frozen():
        return False
    if enable is None:
        r = run(["schtasks", "/Query", "/TN", TASK], capture_output=True, creationflags=NO_WINDOW)
        return r.returncode == 0
    if not enable:
        run(["schtasks", "/Delete", "/TN", TASK, "/F"], capture_output=True, creationflags=NO_WINDOW)
        return False
    user = windows_user()
    path = os.path.join(tempfile.gettempdir(), "weexbot-task.xml")
    with open(path, "w", encoding="utf-16") as f:
        f.write(task_xml(sys.executable, user))
    title = "WeexBot - start when Windows starts"
    script = (f'title {title}& echo.& echo Windows needs the password of the Windows account {user} so the bot can start before anyone signs in.'
              f'& echo Windows keeps it; the bot never sees it. Type it below (nothing shows while you type) and press Enter.& echo.'
              f'& schtasks /Create /TN {TASK} /XML "{path}" /RU "{user}" /RP * /F& del "{path}"& echo.& echo You can close this window.& pause')
    popen(["cmd", "/c", script], creationflags=NEW_CONSOLE)
    return "asked"


class Awake:
    """Keeps Windows from going to sleep while the bot runs (the screen can still turn off), when switched on."""

    def __init__(self, on=False, call=None):
        self.on, self._call = bool(on), call
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            if self.on:
                self.ping()
            time.sleep(30)

    def ping(self):
        try:
            if self._call:
                return self._call()
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x00000001)       # ES_SYSTEM_REQUIRED: resets the sleep timer
        except Exception:
            pass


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
