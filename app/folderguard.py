"""Is Collection (and Temp) really your folder - e.g. the NAS hard disk - or an empty stand-in?

If a disk isn't mounted when the containers start (a failed or slow disk, a USB drive unplugged), Docker
quietly creates an empty folder in its place on the system drive. qBittorrent would then fill the system
drive and Scanarr would file your library into a folder that disappears when the disk comes back.

Each folder gets a small hidden marker file (.scanarr-folder) with an id, remembered on the SSD. If the
marker is missing or different, downloads are paused and nothing is moved until the folder is back
(or you confirm it really is the right folder, e.g. after replacing the disk).

No disk access on a normal cycle: only the kernel's mount table (/proc/self/mountinfo, in memory) is read
and compared with what was recorded. The marker file itself is read when the mount changes (e.g. the
container started without the disk), during housekeeping (the disk is awake then anyway) and while a
folder is missing. New or moved folders get their marker during housekeeping too."""
import json
import logging
import os
import time
import uuid

from . import config

log = logging.getLogger("scanarr")
MARKER = ".scanarr-folder"
TAG = "scanarr-nodisk"
LABEL = {"completed": "Collection", "temp": "Temp"}
_status = {"lost": []}


def _state_file():
    return os.path.join(config.CONFIG_DIR, "folder-guard.json")


def _load():
    try:
        with open(_state_file(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    tmp = _state_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, _state_file())


def _mount_sig(path, mountinfo="/proc/self/mountinfo"):
    """Which mount holds this path: device, root inside it, mount point, type, source. In memory only."""
    best = None
    p = os.path.normpath(path)
    try:
        with open(mountinfo, encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 10 or "-" not in parts:
                    continue
                mp = parts[4].encode().decode("unicode_escape").rstrip("/") or "/"
                if p == mp or p.startswith(mp.rstrip("/") + "/"):
                    k = parts.index("-")
                    if best is None or len(mp) >= len(best[2]):
                        best = [parts[2], parts[3], mp, parts[k + 1], parts[k + 2]]
    except OSError:
        return None
    return best


def _read_marker(path):
    try:
        with open(os.path.join(path, MARKER), encoding="utf-8") as f:
            return json.load(f).get("id")
    except (OSError, ValueError, AttributeError):
        return None


def _adopt(key, path):
    """Remember this folder as the real one (writes the marker, or reuses one already there)."""
    mid = _read_marker(path)
    if not mid:
        mid = uuid.uuid4().hex
        with open(os.path.join(path, MARKER), "w", encoding="utf-8") as f:
            json.dump({"id": mid, "folder": LABEL[key], "created": time.strftime("%Y-%m-%d %H:%M"),
                       "note": "Scanarr uses this file to check this is the real folder. Please keep it."}, f, indent=2)
    return {"path": path, "id": mid, "sig": _mount_sig(path)}


def check(cfg, deep=False):
    """Returns the folders that aren't the real ones (e.g. ["completed"]).
    deep=False (every cycle): no disk access unless the mount changed or a folder is already missing.
    deep=True (the disk is awake anyway): read the markers, adopt new or moved folders."""
    f = cfg.get("folders") or {}
    state, changed, lost = _load(), False, []
    for key in ("completed", "temp"):
        path = f.get(key)
        if not path:
            continue
        st = state.get(key)
        known = bool(st) and st.get("path") == path
        if not deep and key not in _status["lost"]:
            if not known or _mount_sig(path) == st.get("sig"):
                continue                               # nothing changed (new folders are adopted when the disk is awake)
        if not known:
            if os.path.isdir(path):
                try:
                    state[key] = _adopt(key, path)
                    changed = True
                except OSError as e:
                    log.warning("folder check: can't write the marker in %s: %s", path, e)
            continue
        if os.path.isdir(path) and _read_marker(path) == st.get("id"):
            sig = _mount_sig(path)
            if sig != st.get("sig"):                   # e.g. device numbers changed after a reboot
                st["sig"], changed = sig, True
            continue
        lost.append(key)
    if changed:
        _save(state)
    _status["lost"] = lost
    return lost


def lost():
    return list(_status["lost"])


def message(keys=None):
    keys = _status["lost"] if keys is None else keys
    if not keys:
        return None
    names = " and ".join(LABEL[k] for k in keys)
    return (f"{names} isn't your real folder right now - the disk may not be connected or mounted (Scanarr's "
            f"marker file is missing). Downloads are paused and nothing is moved until it's back. If you "
            f"replaced the disk on purpose, press \"This is the right folder\".")


def confirm(cfg):
    """You checked: the current folders are the right ones (e.g. a new disk). Adopt them again."""
    f, state = cfg.get("folders") or {}, _load()
    for key in ("completed", "temp"):
        path = f.get(key)
        if path and os.path.isdir(path):
            try:
                os.remove(os.path.join(path, MARKER))
            except OSError:
                pass
            state[key] = _adopt(key, path)
    _save(state)
    _status["lost"] = []


def guard():
    """Raise before moving files while a folder isn't the real one (status from the last check, no disk access)."""
    if _status["lost"]:
        raise ValueError(message())


def pause_pass(qb, torrents, keys, cfg=None):
    """Pause downloads while a folder is missing; start them again (only those we paused) once it's back."""
    paused = [x for x in torrents if TAG in (x.get("tags") or "").split(", ")]
    if keys:
        from .processor import ACTIVE_DL
        todo = [x["hash"] for x in torrents if x.get("state") in ACTIVE_DL and x not in paused]
        if todo:
            qb.control("stop", todo)
            for h in todo:
                qb.add_tag(h, TAG)
        return todo
    if paused:
        hs = [x["hash"] for x in paused]
        qb.control("start", hs)
        for h in hs:
            qb.remove_tag(h, TAG)
    return []
