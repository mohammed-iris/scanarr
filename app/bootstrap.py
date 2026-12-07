"""First-start wiring for a stack created by the setup wizard (settings["stack"]["managed"]).

Runs inside Scanarr's worker on every cycle until it has fully succeeded, so it doesn't matter which
container starts first or if one restarts: it simply retries. Everything is idempotent.

  qBittorrent: folders, Manual mode, low upload, stop seeding, categories, password in sync
  Search:      install Scanarr's qBittorrent search plugins for the sites you picked, update them daily
  Report:      what was done and what failed, shown in Scanarr (Apps) and to the wizard
"""
import hashlib
import logging
import time

from . import activity, config, indexers, qbitsearch
from .qbit import QBit

log = logging.getLogger("scanarr.bootstrap")


def _fingerprint(username, password):
    return hashlib.sha256(f"{username}\0{password}".encode()).hexdigest()[:16]


def _report(step, ok, msg):
    rep = activity.kv_json("bootstrap_report", {})
    rep[step] = {"ok": ok, "msg": msg, "ts": time.time()}
    activity.kv_set_json("bootstrap_report", rep)


def report():
    return activity.kv_json("bootstrap_report", {})


def qbit_setup(cfg, qb):
    st = cfg.get("stack") or {}
    up = max(int(st.get("upload_kbps") or 50), 1) * 1024
    qb.set_preferences({
        "save_path": "/data/completed", "temp_path_enabled": True, "temp_path": "/data/temp",
        "auto_tmm_enabled": False,
        "up_limit": up,                                     # low upload while downloading
        "max_ratio_enabled": True, "max_ratio": 0, "max_ratio_act": 0,   # stop seeding when finished
        "queueing_enabled": True,
        **({"listen_port": int(st["torrent_port"])} if st.get("torrent_port") else {}),
    })
    for kind in config.KINDS:
        qb.ensure_category(cfg["categories"].get(kind, kind))
    _report("qbittorrent", True, f"folders set, upload limited to {up // 1024} KB/s, seeding stops when done")


def sync_password(cfg, qb):
    """Keep qBittorrent's own login equal to Scanarr's (used only if someone reaches qBit directly)."""
    a = cfg["auth"]
    fp = _fingerprint(a["username"], a["password"])
    if activity.kv_get("qbit_login_fp") == fp:
        return False
    qb.set_preferences({"web_ui_username": a["username"], "web_ui_password": a["password"]})
    activity.kv_set("qbit_login_fp", fp)
    _report("login", True, "qBittorrent login matches Scanarr's")
    return True


_next = {"plugins": 0.0}
RETRY_SECONDS = 120   # don't hold up the worker: a failed plugin install is retried every 2 minutes


def search_plugins(cfg, qb):
    """Install Scanarr's search plugins for the sites you picked in the wizard."""
    names = qbitsearch.wanted_plugins(cfg)
    got = qbitsearch.install_plugins(cfg, qb, names)
    indexers.clear_plugin_cache()
    ok = [f"{qbitsearch.CATALOGUE[n]} {v}" for n, v in got.items() if v]
    missing = [qbitsearch.CATALOGUE[n] for n, v in got.items() if not v]
    msg = f"search plugins ready: {', '.join(ok) or 'none'}" + (f"; couldn't install: {', '.join(missing)}" if missing else "")
    # once: other plugins (e.g. ones qBittorrent came with) are turned off, so a search waits only for these
    # sites. They stay installed: turn them on in Settings when you want them. Never again after that.
    if ok and activity.kv_get("plugins_trimmed") is None:
        off = qbitsearch.disable_others(qb)
        activity.kv_set("plugins_trimmed", str(time.time()))
        if off:
            msg += f"; turned off {len(off)} other plugin{'s' if len(off) != 1 else ''} (Settings turns them back on)"
    _report("indexers", not missing, msg)
    if missing and not ok:
        raise RuntimeError(msg)
    activity.kv_set("plugins_updated", str(time.time()))


def plugins_daily(cfg):
    """Once a day: newer versions of the search plugins (sites change; fixes reach you without a Scanarr update)."""
    try:
        last = float(activity.kv_get("plugins_updated") or 0)
    except ValueError:
        last = 0.0
    if time.time() - last < qbitsearch.UPDATE_EVERY:
        return None
    activity.kv_set("plugins_updated", str(time.time()))
    qb = QBit.from_cfg(cfg["qbit"])
    try:
        changed = qbitsearch.update_plugins(cfg, qb)
        indexers.clear_plugin_cache()
        if changed:
            log.info("search plugins updated: %s", changed)
            activity.log("Search plugins", "update", "", ", ".join(f"{k} {v}" for k, v in changed.items()))
        return changed
    except Exception as e:
        log.warning("search plugin update failed: %s", e)
        return None
    finally:
        qb.close()


def run(cfg):
    """Returns True once everything is done. Safe to call every cycle."""
    st = cfg.get("stack") or {}
    if not st.get("managed"):
        return True
    qb = QBit.from_cfg(cfg["qbit"])
    try:
        try:
            qb.version()
        except Exception as e:
            _report("qbittorrent", False, f"waiting for qBittorrent ({str(e)[:80]})")
            return False
        sync_password(cfg, qb)  # every cycle: cheap no-op unless the login changed
        done = bool(st.get("bootstrap_done"))
        if not done:
            rev = str(st.get("rev") or "1")
            if activity.kv_get("bootstrap_qbit") != rev:     # once per install / Repair
                qbit_setup(cfg, qb)
                activity.kv_set("bootstrap_qbit", rev)
        # a new stack, or one set up before 1.9 (it searched with Prowlarr): install the plugins once
        if not done or activity.kv_get("plugins_updated") is None:
            if time.time() < _next["plugins"]:
                return done
            try:
                search_plugins(cfg, qb)
            except Exception as e:
                _next["plugins"] = time.time() + RETRY_SECONDS
                _report("indexers", False, f"search plugins not installed yet: {str(e)[:150]} - retrying")
                return done
            if not done:
                return _done()
    finally:
        qb.close()
    plugins_daily(cfg)
    return True


def _done():
    new = config.load()
    new.setdefault("stack", {})["bootstrap_done"] = True
    config.save(new)
    _report("done", True, "setup complete")
    log.info("stack bootstrap complete")
    return True
