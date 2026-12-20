"""Start when Windows starts (a Task Scheduler task that runs before sign-in) and keep the computer awake.
Run:  python tests/test_boot.py"""
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tb import desktop  # noqa: E402

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
x = desktop.task_xml(r"C:\Users\Dan & Co\WeexBot\WeexBot.exe", r"DESKTOP-1\danny")
root = ET.fromstring(x.replace('encoding="UTF-16"', ""))
g = lambda path: root.find(path, NS)
check("the task starts at boot, a minute in", g("t:Triggers/t:BootTrigger/t:Delay").text == "PT1M")
check("as this Windows account, with its password kept by Windows (so the bot's encrypted keys open before sign-in)",
      g("t:Principals/t:Principal/t:UserId").text == r"DESKTOP-1\danny" and g("t:Principals/t:Principal/t:LogonType").text == "Password")
check("never stopped for running long (Windows' default stops a task after 3 days)", g("t:Settings/t:ExecutionTimeLimit").text == "PT0S")
check("not stopped on battery, restarted a minute after a crash, one copy at a time",
      g("t:Settings/t:StopIfGoingOnBatteries").text == "false" and g("t:Settings/t:DisallowStartIfOnBatteries").text == "false"
      and g("t:Settings/t:RestartOnFailure/t:Interval").text == "PT1M" and g("t:Settings/t:MultipleInstancesPolicy").text == "IgnoreNew")
check("runs the program quietly without the icon by the clock (there is no desktop before sign-in), paths escaped",
      g("t:Actions/t:Exec/t:Command").text == r"C:\Users\Dan & Co\WeexBot\WeexBot.exe" and g("t:Actions/t:Exec/t:Arguments").text == "--quiet --no-tray"
      and g("t:Actions/t:Exec/t:WorkingDirectory").text == r"C:\Users\Dan & Co\WeexBot" and "&amp;" in x)

calls, opened = [], []
real = (desktop.sys.platform, desktop.frozen)
desktop.sys.platform, desktop.frozen = "win32", lambda: True
try:
    class R:
        def __init__(self, rc):
            self.returncode = rc
    state = {"exists": False}
    run = lambda a, **k: calls.append(a) or R(0 if state["exists"] else 1)
    check("reads off when there is no task", desktop.boot_task(None, run=run) is False and calls[-1][:3] == ["schtasks", "/Query", "/TN"])
    r = desktop.boot_task(True, run=run, popen=lambda a, **k: opened.append((a, k)))
    cmd = opened[-1][0][2]
    check("turning on opens a window where Windows asks for the password; the bot passes none",
          r == "asked" and opened[-1][0][:2] == ["cmd", "/c"] and "/RP *" in cmd and "/XML" in cmd and "/TN WeexBot" in cmd
          and opened[-1][1]["creationflags"] == desktop.NEW_CONSOLE, cmd)
    state["exists"] = True
    check("reads on once the task is there", desktop.boot_task(None, run=run) is True)
    desktop.boot_task(False, run=run)
    check("turning off deletes the task", calls[-1] == ["schtasks", "/Delete", "/TN", "WeexBot", "/F"])
finally:
    desktop.sys.platform, desktop.frozen = real

pings = []
a = desktop.Awake(False, call=lambda: pings.append(1))
a.ping()
check("keep awake: one ping resets Windows' sleep timer", pings == [1])
check("off by default", a.on is False)

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
