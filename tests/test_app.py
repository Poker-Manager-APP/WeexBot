"""The program as a whole on a stand-in exchange: first run, keys put to use, mode switching, starting without internet.
Run:  python tests/test_app.py"""
import json
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tb import vault
from tb.app import App
from tb.exchange import PaperExchange

ok = True


def check(name, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail and not cond else ""))
    ok &= bool(cond)


online = {"up": True}


feeds = []


class Feed:
    def __init__(self, exchange="weex"):
        if not online["up"]:
            raise ConnectionError("no route to WEEX")
        feeds.append(exchange)

    def closed_candles(self, sym, tf, limit=300):
        step = {"1m": 60, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}[tf]
        now = int(time.time() // step) * step
        return [(int((now - (limit - k) * step) * 1000), 60000 * (1 + 0.002 * k), 10.0) for k in range(limit)]

    def last_price(self, sym):
        return 96000.0

    def contract_size(self, sym):
        return 0.001

    def has_symbol(self, sym):
        return True


made = []


made_weex = made = []


class FakeWeex(PaperExchange):
    def __init__(self, key, secret, passphrase, read_only=True, wallet_includes_upnl=False):
        super().__init__(Feed(), start_usdt=500.0, name="WEEX", can_bank=False)
        self.key, self.secret, self.passphrase, self.read_only = key, secret, passphrase, read_only
        made_weex.append(self)

    def load(self):
        pass


markets = []


class FakeMarket:
    def __init__(self, key):
        self.key, self.stop = key, threading.Event()

    def set_coins(self, c):
        pass

    def picture(self, coin):
        return None

    def status(self):
        return {"note": "ok", "last_ok": 0, "coins": {}}


def start_market(key):
    if not key:
        return None
    markets.append(FakeMarket(key))
    return markets[-1]


def wait(cond, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def new_app(home, env=None):
    return App(home, os.path.join(ROOT, "config.example.toml"), env=env or {}, sealer=vault.Plain(), make_paper_feed=Feed, start_market=start_market, make_weex=FakeWeex)


home = tempfile.mkdtemp()
app = new_app(home)
check("first run: config.toml and the vault are created in the settings folder", sorted(os.listdir(home)) == ["config.toml", "vault.bin"] and not app.vault.has_password())
text = open(os.path.join(home, "config.toml")).read().replace("poll_seconds = 30", "poll_seconds = 1")
open(os.path.join(home, "config.toml"), "w").write(text)
check("before the bot is built the app reports that it is starting", app.status()["starting"] and app.status()["mode"] == "paper")
t = threading.Thread(target=app.run, daemon=True)
t.start()
check("paper mode starts with no keys at all", wait(lambda: app.bot is not None and app.bot.status.get("equity")) and app.status()["mode"] == "paper")
check("commands reach the running bot", app.submit("pause", {})["ok"] and wait(lambda: app.bot.status["paused"]) and app.submit("resume", {})["ok"])

# keys put to use without a restart
bot = app.bot
app.vault.set_key("coinalyze", "coinalyze-key-12345678")
msg = app.apply_key("coinalyze")
check("a Coinalyze key starts the market feed at once", "started" in msg and app.bot is bot and bot.market is markets[-1] and markets[-1].key == "coinalyze-key-12345678")
first = markets[-1]
app.vault.set_key("coinalyze", "coinalyze-key-99999999")
app.apply_key("coinalyze")
check("replacing it stops the old feed and starts a new one", first.stop.is_set() and bot.market.key == "coinalyze-key-99999999")
app.vault.remove_key("coinalyze")
check("removing it switches the feed off", "off" in app.apply_key("coinalyze") and bot.market is None)
app.vault.set_key("anthropic", "claude-key-abcdefgh1234")
check("a Claude key switches AI decisions on at once", "can run" in app.apply_key("anthropic") and callable(bot.ask))
app.vault.remove_key("anthropic")
check("removing it switches them off", "off" in app.apply_key("anthropic") and bot.ask is None)

# mode
try:
    app.set_mode("live")
    check("live is refused without the WEEX keys", False)
except ValueError as e:
    check("live is refused without the WEEX keys", "WEEX API key, secret and passphrase" in str(e) and app.mode == "paper")
app.vault.set_key("weex_key", "weex-key-00000000001")
app.vault.set_key("weex_secret", "weex-secret-000000002")
try:
    app.set_mode("dry_run")
    check("the passphrase is required too", False)
except ValueError as e:
    check("the passphrase is required too", "passphrase" in str(e))
app.vault.set_key("weex_passphrase", " Ab12x ")
d = {k["id"]: k for k in app.vault.describe()}
check("a short passphrase is accepted, and the app is never shown any part of it", app.vault.key("weex_passphrase") == "Ab12x" and d["weex_passphrase"]["set"]
      and d["weex_passphrase"]["tail"] == "" and d["weex_key"]["tail"] == "0001")
check("in paper mode a saved WEEX key causes no restart", "once the mode" in app.apply_key("weex_key") and not app.restart.is_set())
app.set_mode("dry_run")
check("switching to dry-run rebuilds the bot on the real-account adapter, read-only, with the saved key",
      wait(lambda: app.bot is not None and app.bot is not bot and app.mode == "dry_run") and made[-1].read_only is True
      and (made[-1].key, made[-1].secret, made[-1].passphrase) == ("weex-key-00000000001", "weex-secret-000000002", "Ab12x") and app.bot.dry and app.bot.exn == "WEEX")
check("each mode keeps its own state file", wait(lambda: os.path.exists(os.path.join(home, "state_weex_dry_run.json"))) and os.path.exists(os.path.join(home, "state_weex_paper.json")))
n = len(made)
app.vault.set_key("weex_passphrase", "Other9phrase")
app.apply_key("weex_passphrase")
check("replacing a WEEX key outside paper mode restarts the bot with it", wait(lambda: len(made) > n and app.bot is not None) and made[-1].passphrase == "Other9phrase")
app.set_mode("live")
check("live: orders are allowed on the adapter", wait(lambda: app.mode == "live" and app.bot is not None) and made[-1].read_only is False and not app.bot.dry)
check("the chosen mode is remembered", json.load(open(os.path.join(home, "local.json"))) == {"mode": "live"})

# program settings changed in the app: nothing has to be edited in a file
a0 = app.app_settings()
check("program settings start from the built-in defaults", a0["alerts"]["ntfy_topic"] == "" and a0["fees"]["taker"] == 0.00055 and a0["fees"]["maker"] == 0.00018 and a0["home_network"] is False and a0["port"] == 8787)
bot = app.bot
msg = app.set_app_settings({"ntfy_topic": "toobit-abcdefgh1234"})
check("phone alerts: set in the app, saved, and switched on in the running bot without a restart",
      "on" in msg and callable(bot.notify) and app.bot is bot and json.load(open(os.path.join(home, "local.json")))["alerts"]["ntfy_topic"] == "toobit-abcdefgh1234")
for bad, why in (({"ntfy_topic": "short"}, "12 to 64"), ({"heartbeat_url": "http://insecure"}, "https://"), ({"fees": {"taker": 0.5}}, "between 0% and 1%"),
                 ({"poll_seconds": 1}, "between 5 and 600"), ({"port": 80}, "between 1024"), ({"session_hours": 0}, "between 1 and 720"), ({}, "nothing to change")):
    try:
        app.set_app_settings(bad)
        check(f"refused: {bad}", False)
    except ValueError as e:
        check(f"refused: {bad}", why in str(e), str(e))
app.set_app_settings({"ntfy_topic": ""})
check("phone alerts: switched off again", app.bot.notify is None and app.app_settings()["alerts"]["ntfy_topic"] == "")
app.set_app_settings({"fees": {"taker": 0.0004}, "poll_seconds": 5})
check("fees and the check interval: the bot restarts with them", wait(lambda: app.bot is not None and app.bot is not bot and abs(app.bot.cost_side - 0.0006) < 1e-12) and app.cfg["poll_seconds"] == 5)
app.set_app_settings({"session_hours": 24})
check("sign-in length and access are remembered", app.app_settings()["session_hours"] == 24 and app.load_cfg()["dashboard"]["host"] == "127.0.0.1")
app.bot.command("strategy_add", {"fields": {"kind": "rsi"}})
n_strats = len(app.bot.S["strategies"])
live_keys = (app.vault.key("weex_key"), app.vault.secret())
app.reset_mode()
check("reset a mode: its strategies and history go back to the defaults; keys, password and sign-ins are untouched",
      wait(lambda: app.bot is not None and len(app.bot.S["strategies"]) == n_strats - 1) and (app.vault.key("weex_key"), app.vault.secret()) == live_keys)
app.vault.set_password("first-password-123")
old_secret = app.vault.secret()
app.vault.clear_password()
check("forgot the password: it is cleared on the bot's computer, every device is signed out, the keys stay",
      not app.vault.has_password() and app.vault.secret() != old_secret and app.vault.key("weex_key") == live_keys[0])

# no internet at start
online["up"] = False
app.set_mode("paper")
check("without a connection the program stays up and says why", wait(lambda: app.bot is None and "cannot start" in app.note) and "no route to WEEX" in app.status()["note"])
check("commands are answered with the reason instead of hanging", app.submit("pause", {})["ok"] is False)
online["up"] = True
app.restart.set()
check("it starts by itself once the connection is back", wait(lambda: app.bot is not None and app.mode == "paper"))

# checks that fail after the start: the reason is on the screen, not only in bot.log
class PermissionDenied(Exception):
    pass


def refuse():
    raise PermissionDenied('weex {"code":-1056,"msg":"Invalid IP address."}')


wait(lambda: bool(app.bot and app.bot.status))                # its first check has finished
b0 = app.bot
real_step, poll = b0.step, app.cfg["poll_seconds"]
b0.step = refuse
app.cfg["poll_seconds"] = 0.2
check("checks that keep failing are reported with the status, in words", wait(lambda: (app.status().get("fail") or {}).get("n", 0) >= 2)
      and "refused the API key" in app.status()["fail"]["msg"] and "allow-list" in app.status()["fail"]["msg"] and "Invalid IP address" in app.status()["fail"]["msg"]
      and app.status().get("positions") is not None)
b0.status, keep = {}, b0.status
check("... and on the start screen when no check has worked yet", wait(lambda: app.status().get("starting") and "checks are failing" in app.status()["note"]
      and "allow-list" in app.status()["note"]))
b0.status, b0.step = keep, real_step
check("the notice goes away with the first check that works", wait(lambda: app.status().get("fail") is None and app.note == "running"))
app.cfg["poll_seconds"] = poll

# ---- WEEX is the only exchange
info = app.exchange_info()
check("the exchange is WEEX, with nothing to switch to", app.exchange() == "weex" and [e["id"] for e in info["exchanges"]] == ["weex"]
      and app.app_settings()["exchange"] == "weex" and app.bot.exn == "WEEX" and app.bot.status["can_bank"] is False)
for bad in ("toobit", "weex"):
    try:
        app.set_exchange(bad)
        check(f"refused: exchange {bad}", False)
    except ValueError as e:
        check(f"refused: exchange {bad}", "WEEX only" in str(e) or "already on WEEX" in str(e), str(e))
check("practice mode imitates WEEX: maker fee from the settings, no simulated money moves", app.bot.ex.CAN_BANK is False and app.bot.ex.NAME == "WEEX" and feeds[-1] == "weex")
app.quit.set()
t.join(5)
check("quit stops the loop", not t.is_alive())

# a second start reads everything back
app2 = new_app(home)
check("after a restart: mode, keys and state come back from the settings folder", app2.load_cfg()["mode"] == "paper" and app2.vault.key("weex_key") == "weex-key-00000000001")
s = app2.once()
check("--once makes one pass and reports", s["mode"] == "paper" and s["equity"] > 0)

# old .env files keep working
app3 = new_app(tempfile.mkdtemp(), env={"WEEX_API_KEY": "env-weex-key-0000001", "WEEX_API_SECRET": "env-weex-secret-00002", "DASHBOARD_PASSWORD": "env-password-123"})
check("keys and password from an old .env file are still honoured", app3.vault.has_password() and app3.vault.key("weex_key") == "env-weex-key-0000001")

# a broken config.toml
bad = tempfile.mkdtemp()
open(os.path.join(bad, "config.toml"), "w").write('mode = "paper"\n[guard]\ngoal_multipel = 2\n')
app4 = new_app(bad)
t4 = threading.Thread(target=app4.run, daemon=True)
t4.start()
check("a mistake in config.toml is reported in the app, naming the setting", wait(lambda: "goal_multipel" in app4.note))
app4.quit.set()

sys.exit(0 if ok else 1)
