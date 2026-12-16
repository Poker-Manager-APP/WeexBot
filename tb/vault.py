"""Where the app keeps its secrets: the app password (as a salted hash) and the API keys.

On Windows the file is encrypted by Windows itself (DPAPI), tied to the Windows account that runs the bot: another
user or another computer cannot read it. On other systems there is no such service, so the file is only protected
by its permissions (owner read/write) and `protected` is False.

Nothing here is ever sent to the app: the app can set or remove a key and sees only whether it is set and its last
four characters. Keys in a .env file still work as a fallback; a key saved in the app wins.
"""
import hashlib
import hmac
import json
import os
import secrets
import sys

KEYS = {   # id: (label, .env name, what it is for)
    "weex_key": ("WEEX API key", "WEEX_API_KEY", "needed for Read-only and LIVE on WEEX"),
    "weex_secret": ("WEEX API secret", "WEEX_API_SECRET", "needed for Read-only and LIVE on WEEX"),
    "weex_passphrase": ("WEEX API passphrase", "WEEX_API_PASSPHRASE", "the phrase you chose when you made the WEEX key"),
    "anthropic": ("Claude API key", "ANTHROPIC_API_KEY", "for AI decision strategies"),
    "coinalyze": ("Coinalyze API key", "COINALYZE_API_KEY", "free; turns on the Market tab"),
}
PHRASES = {"weex_passphrase"}      # chosen by the user, so they may be short: no length floor of 8, and no last-four hint in the app
ITERATIONS = 200_000
MIN_PASSWORD = 10


# ---------------------------------------------------------------- Windows DPAPI
def _dpapi(data, protect):
    import ctypes
    import ctypes.wintypes as wt

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    if protect:
        okay = crypt32.CryptProtectData(ctypes.byref(src), "Trading bot", None, None, None, 0, ctypes.byref(out))
    else:
        okay = crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out))
    if not okay:
        raise OSError("Windows could not " + ("encrypt" if protect else "decrypt") + " the key file (was it made by another Windows account?)")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


class Dpapi:
    protected = True

    def seal(self, data):
        return b"DPAPI1" + _dpapi(data, True)

    def open(self, data):
        if not data.startswith(b"DPAPI1"):
            raise OSError("the key file is not in the expected format")
        return _dpapi(data[6:], False)


class Plain:
    protected = False

    def seal(self, data):
        return b"PLAIN1" + data

    def open(self, data):
        if not data.startswith(b"PLAIN1"):
            raise OSError("the key file is not in the expected format")
        return data[6:]


def default_sealer():
    if sys.platform == "win32":
        s = Dpapi()
        if s.open(s.seal(b"self-test")) == b"self-test":         # refuse to rely on it if the round trip fails
            return s
    return Plain()


# ---------------------------------------------------------------- the vault
class Vault:
    def __init__(self, path, sealer=None, env=None):
        self.path, self.sealer, self.env = path, sealer or default_sealer(), os.environ if env is None else env
        self.d = {"keys": {}, "password": None, "session_secret": secrets.token_hex(32)}
        if os.path.exists(path):
            with open(path, "rb") as f:
                self.d.update(json.loads(self.sealer.open(f.read()).decode()))
            gone = [k for k in self.d["keys"] if k not in KEYS]       # keys of a service the bot no longer uses (Toobit): deleted
            if gone:
                for k in gone:
                    del self.d["keys"][k]
                self._save()
        else:
            self._save()

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(self.sealer.seal(json.dumps(self.d).encode()))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    # ---- app password
    @staticmethod
    def _hash(pw, salt):
        return hashlib.pbkdf2_hmac("sha256", str(pw).encode(), bytes.fromhex(salt), ITERATIONS).hex()

    def has_password(self):
        return bool(self.d["password"]) or bool(self.env.get("DASHBOARD_PASSWORD"))

    def set_password(self, pw):
        if len(str(pw)) < MIN_PASSWORD:
            raise ValueError(f"the password needs at least {MIN_PASSWORD} characters")
        salt = secrets.token_hex(16)
        self.d["password"] = {"salt": salt, "hash": self._hash(pw, salt)}
        self.rotate_secret()                                       # a new password signs every device out

    def clear_password(self):
        """Forgets the app password and signs every device out. The keys stay. Only reachable from the bot's own
        computer (the icon by the clock), never from the app."""
        self.d["password"] = None
        self.rotate_secret()

    def check_password(self, pw):
        p = self.d["password"]
        if p:
            return hmac.compare_digest(self._hash(pw, p["salt"]), p["hash"])
        env = self.env.get("DASHBOARD_PASSWORD") or ""
        return bool(env) and hmac.compare_digest(hashlib.sha256(str(pw).encode()).digest(), hashlib.sha256(env.encode()).digest())

    # ---- session signing
    def secret(self):
        return self.d["session_secret"]

    def rotate_secret(self):
        self.d["session_secret"] = secrets.token_hex(32)
        self._save()

    # ---- API keys
    def key(self, kid):
        """The key to use: the one saved in the app, otherwise the one in .env, otherwise ''."""
        return self.d["keys"].get(kid) or self.env.get(KEYS[kid][1], "") or ""

    def set_key(self, kid, value):
        if kid not in KEYS:
            raise ValueError("unknown key")
        if kid in PHRASES:
            v = str(value).strip()
            if not 1 <= len(v) <= 100 or not v.isascii() or not v.isprintable():
                raise ValueError("that does not look like a passphrase (1 to 100 characters)")
        else:
            v = "".join(str(value).split())
            if not 8 <= len(v) <= 400 or not v.isascii() or not v.isprintable():
                raise ValueError("that does not look like an API key (8 to 400 characters, no spaces)")
        self.d["keys"][kid] = v
        self._save()

    def remove_key(self, kid):
        if kid not in KEYS:
            raise ValueError("unknown key")
        self.d["keys"].pop(kid, None)
        self._save()

    def describe(self):
        """What the app may see: never a key itself."""
        out = []
        for kid, (label, env_name, what) in KEYS.items():
            saved, env = self.d["keys"].get(kid), self.env.get(env_name, "")
            v = saved or env
            out.append({"id": kid, "label": label, "what": what, "set": bool(v), "tail": v[-4:] if v and len(v) >= 12 and kid not in PHRASES else "",
                        "where": "app" if saved else (".env file" if env else "")})
        return out
