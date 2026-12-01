"""Read Temp/Completed folders from qBittorrent so they're only configured in one place."""
import os
import time

from .qbit import QBit

_cache = {"ts": 0, "key": None, "val": None}


class FoldersUnavailable(Exception):
    pass


def _map(p, pm):
    from .config import map_path
    p = map_path(p, pm)
    return os.path.normpath(p) if p else ""


def from_qbit(cfg, max_age=60, qb=None):
    key = (cfg["qbit"].get("url"), cfg["qbit"].get("api_key"), cfg["qbit"].get("username"))
    if _cache["key"] == key and time.time() - _cache["ts"] < max_age:
        return _cache["val"]
    own = qb is None
    qb = qb or QBit.from_cfg(cfg["qbit"])
    try:
        p = qb.preferences()
    except Exception as e:
        raise FoldersUnavailable(f"can't read folders from qBittorrent: {e}") from e
    finally:
        if own:
            qb.close()
    pm = cfg.get("path_map") or {}
    val = {"completed": _map(p.get("save_path", ""), pm),
           "temp": _map(p.get("temp_path", ""), pm) if p.get("temp_path_enabled") else ""}
    if not val["completed"]:
        raise FoldersUnavailable("qBittorrent has no Default Save Path set")
    _cache.update(ts=time.time(), key=key, val=val)
    return val


def attach(cfg, qb=None):
    """Return cfg with cfg["folders"] filled from qBittorrent."""
    cfg["folders"] = from_qbit(cfg, qb=qb)
    return cfg


def clear():
    _cache.update(ts=0, key=None, val=None)


# ---------------------------------------------------------------- folders that would vanish with the container
def _mount_points(mountinfo="/proc/self/mountinfo"):
    out = []
    try:
        with open(mountinfo, encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) > 4:
                    out.append(parts[4].encode().decode("unicode_escape"))   # "\040" = space
    except OSError:
        pass
    return out


def not_mounted(paths, in_docker=None, mountinfo="/proc/self/mountinfo"):
    """Folders that live inside the container itself (not a folder from your disk). Files saved there are
    lost when the container is recreated, e.g. on an update. Reads the kernel's mount table only - no disk access."""
    if in_docker is None:
        in_docker = os.path.exists("/.dockerenv")
    if not in_docker:
        return []
    mounts = [m.rstrip("/") or "/" for m in _mount_points(mountinfo)]
    bad = []
    for p in paths:
        if not p:
            continue
        p = os.path.normpath(p)
        best = max((m for m in mounts if m == "/" or p == m or p.startswith(m + "/")), key=len, default="/")
        if best == "/":
            bad.append(p)
    return bad
