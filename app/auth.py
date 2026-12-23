"""Simple login for the web UI. Credentials are printed to the log at every start,
so `docker logs scanarr` shows them if you forget."""
import hashlib
import hmac
import logging
import os
import secrets
import time

from . import config

log = logging.getLogger("scanarr")
COOKIE = "scanarr_session"
MAX_AGE = 30 * 86400


def ensure(announce=True):
    cfg = config.load()
    a = cfg["auth"]
    changed = False
    if not a.get("secret"):
        a["secret"] = secrets.token_hex(32)
        changed = True
    env_user, env_pass = os.environ.get("SCANARR_USERNAME"), os.environ.get("SCANARR_PASSWORD")
    if env_user or env_pass:
        # Applied once per value (and after a Repair), so a login changed in Settings isn't put back
        fp = _env_fingerprint(a, env_user, env_pass, (cfg.get("stack") or {}).get("rev"))
        if a.get("env_applied") != fp:
            a["username"], a["password"] = env_user or a["username"], env_pass or a["password"]
            a["env_applied"] = fp
            changed = True
    if not a.get("password"):
        a["password"] = secrets.token_urlsafe(9)
        changed = True
    if changed:
        config.save(cfg)
    if announce:
        bar = "=" * 60
        print(f"\n{bar}\n  Scanarr web login\n    username: {a['username']}\n    password: {a['password']}\n"
              f"  (change it in Settings > Login, or set SCANARR_USERNAME / SCANARR_PASSWORD)\n{bar}\n",
              flush=True)
    return a


def _env_fingerprint(a, user, password, rev):
    """Which compose-file login was applied last. Keyed, so it says nothing about the password itself."""
    return hashlib.scrypt(f"{user}\0{password}\0{rev or ''}".encode(), salt=a["secret"].encode(), n=2**14, r=8, p=1).hex()


def _sig(a, user, exp):
    # password is part of the key, so changing it logs everyone out
    key = (a["secret"] + a["password"]).encode()
    return hmac.new(key, f"{user}|{exp}".encode(), hashlib.sha256).hexdigest()


def make_token(a):
    exp = int(time.time()) + MAX_AGE
    return f"{a['username']}|{exp}|{_sig(a, a['username'], exp)}"


def valid(token):
    if not token:
        return False
    try:
        user, exp, sig = token.rsplit("|", 2)   # a "|" in the username must not break the session
        a = config.load()["auth"]
        return (user == a["username"] and int(exp) > time.time()
                and hmac.compare_digest(sig, _sig(a, user, int(exp))))
    except (ValueError, KeyError):
        return False


def check_login(username, password):
    a = config.load()["auth"]
    ok_u = hmac.compare_digest((username or "").encode(), a["username"].encode())
    ok_p = hmac.compare_digest((password or "").encode(), a["password"].encode())
    return a if ok_u and ok_p else None
