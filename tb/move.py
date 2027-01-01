"""Moving the bot to another computer: one file with everything it knows (strategies, settings, open trades it manages, history,
the scorecard) and nothing secret (no API keys, no app password). Two bots must never run one account, so the file always
arrives with the bot OFF: it is turned on there by hand, once this one is off."""
import json
import os
import re
import tempfile
import time

from . import core

KIND = "weexbot-move"
STATES = ("state_weex_live.json", "state_weex_dry_run.json", "state_weex_paper.json")
LOCAL_KEEP = ("mode", "alerts", "fees", "poll_seconds", "update_repo")      # the rest of local.json belongs to one computer (port, start with Windows, ...)
MAX_BYTES = 24 * 1024 * 1024


def pack(home, version):
    """The move file, as a dict ready for JSON."""
    files = {}
    for name in STATES + ("signals.json", "local.json"):
        p = os.path.join(home, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                files[name] = json.load(f)
    for name in STATES:
        st = files.get(name)
        if st and isinstance(st.get("settings"), dict) and name != "state_weex_paper.json":
            st["settings"]["off"] = True                      # it arrives switched off
            st.pop("secret", None)
    loc = files.get("local.json") or {}
    loc = {k: loc[k] for k in LOCAL_KEEP if k in loc}
    loc["alerts"] = {k: v for k, v in (loc.get("alerts") or {}).items() if k != "app_url"}      # the new computer has an address of its own
    files["local.json"] = loc
    p = os.path.join(home, "config.toml")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            files["config.toml"] = f.read()
    return {"kind": KIND, "version": version, "time": time.time(), "files": files}


def check(data):
    """Raises ValueError unless `data` is a move file this version can take. Returns what is in it, for the message."""
    if not isinstance(data, dict) or data.get("kind") != KIND or not isinstance(data.get("files"), dict):
        raise ValueError("that is not a move file from this bot")
    files = data["files"]
    extra = set(files) - set(STATES) - {"signals.json", "local.json", "config.toml"}
    if extra:
        raise ValueError("the move file holds something unexpected: " + ", ".join(sorted(map(str, extra)))[:100])
    for name in STATES:
        st = files.get(name)
        if st is None:
            continue
        if not isinstance(st, dict) or not isinstance(st.get("settings"), dict):
            raise ValueError(f"{name} in the move file is damaged")
        try:
            core.validate_settings(json.loads(json.dumps(st["settings"])))
        except ValueError as e:
            raise ValueError(f"the settings in {name} are not accepted: " + str(e).replace("settings problems:\n  - ", "")[:200])
        except (KeyError, TypeError, AttributeError):
            raise ValueError("the move file was made by another version of the bot: update both to the latest version and download it again")
    if not isinstance(files.get("signals.json", []), list) or not isinstance(files.get("local.json", {}), dict):
        raise ValueError("the move file is damaged")
    if (files.get("local.json") or {}).get("mode", "paper") not in ("paper", "dry_run", "live"):
        raise ValueError("the move file is damaged")
    if "config.toml" in files:
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.toml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(str(files["config.toml"]))
            try:
                core.load_config(p)
            except Exception as e:
                raise ValueError(f"config.toml in the move file is not accepted: {str(e)[:200]}")
    mode = (files.get("local.json") or {}).get("mode", "paper")
    return {"mode": mode, "strategies": len(((files.get(f"state_weex_{mode}.json") or {}).get("settings") or {}).get("strategies") or []),
            "from": str(data.get("version") or "?")[:12]}


def unpack(home, data):
    """Writes the files of a checked move file. What was there is kept in a folder backup-<time>."""
    files = data["files"]
    back = os.path.join(home, time.strftime("backup-%Y%m%d-%H%M%S"))
    os.makedirs(back, exist_ok=True)
    for name in STATES + ("signals.json", "local.json", "config.toml"):
        p = os.path.join(home, name)
        if os.path.exists(p):
            with open(p, "rb") as f, open(os.path.join(back, name), "wb") as g:
                g.write(f.read())
    own = {}
    try:
        with open(os.path.join(home, "local.json"), encoding="utf-8") as f:
            own = json.load(f)
    except (OSError, ValueError):
        pass
    for name, body in files.items():
        if name == "local.json":
            body = {**own, **{k: v for k, v in body.items() if k in LOCAL_KEEP}}
        if name in STATES and name != "state_weex_paper.json":
            body["settings"]["off"] = True                    # whatever the file says: never two bots at once
        tmp = os.path.join(home, name + ".new")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body) if name == "config.toml" else json.dump(body, f)
        os.replace(tmp, os.path.join(home, name))
    return back
