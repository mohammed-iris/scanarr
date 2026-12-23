"""Automatic nightly backups of the settings and history, and a damage check at startup.

Backups live in <Config>/backups (on the SSD with the rest of Scanarr's own files), one zip per day,
the newest `backup_keep` (default 7) are kept. They are the same zip as Settings -> Backup -> Download,
so any of them can be restored from Settings -> Backup."""
import io
import json
import logging
import os
import sqlite3
import tempfile
import time
import zipfile

from . import config

log = logging.getLogger("scanarr")
PREFIX, SUFFIX = "scanarr-auto-", ".zip"
_startup = {"messages": []}   # what the startup check found (shown in Settings and the status bar)


def folder():
    return os.path.join(config.CONFIG_DIR, "backups")


def db_path():
    return os.path.join(config.CONFIG_DIR, "scanarr.db")


def make_zip():
    """settings.json + a consistent copy of the history database (safe while Scanarr is running)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if not os.path.exists(config.SETTINGS_FILE):
            config.save(config.load())
        with open(config.SETTINGS_FILE, "rb") as f:
            z.writestr("settings.json", f.read())
        if os.path.exists(db_path()):
            with tempfile.TemporaryDirectory() as td:
                tmp = os.path.join(td, "scanarr.db")
                src, dst = sqlite3.connect(db_path()), sqlite3.connect(tmp)
                try:
                    with dst:
                        src.backup(dst)
                finally:
                    src.close()
                    dst.close()
                with open(tmp, "rb") as f:
                    z.writestr("scanarr.db", f.read())
        z.writestr("README.txt", "Scanarr backup: settings (including API keys and login) and history.\n"
                                 "Restore it in Scanarr > Settings > Backup. Keep it private.\n")
    return buf.getvalue()


def listing():
    try:
        names = sorted(n for n in os.listdir(folder()) if n.startswith(PREFIX) and n.endswith(SUFFIX))
    except OSError:
        return []
    out = []
    for n in reversed(names):
        p = os.path.join(folder(), n)
        try:
            out.append({"name": n, "size": os.path.getsize(p), "ts": os.path.getmtime(p)})
        except OSError:
            pass
    return out


def daily(cfg, today=None):
    """Once a day: write today's backup and drop the oldest. Cheap when today's already exists."""
    keep = int(cfg.get("backup_keep") or 0)
    if keep <= 0:
        return None
    today = today or time.strftime("%Y-%m-%d")
    name = f"{PREFIX}{today}{SUFFIX}"
    path = os.path.join(folder(), name)
    if os.path.exists(path):
        return None
    os.makedirs(folder(), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(make_zip())
    config.private(tmp)               # settings.json inside has the login and API keys
    os.replace(tmp, path)
    for old in listing()[keep:]:
        try:
            os.remove(os.path.join(folder(), old["name"]))
        except OSError:
            pass
    return name


def read(name):
    """One automatic backup's bytes (for download). Only plain names from listing() are allowed."""
    if os.path.basename(name) != name or not (name.startswith(PREFIX) and name.endswith(SUFFIX)):
        raise FileNotFoundError(name)
    with open(os.path.join(folder(), name), "rb") as f:
        return f.read()


def _latest_with(member):
    for b in listing():
        try:
            with zipfile.ZipFile(os.path.join(folder(), b["name"])) as z:
                data = z.read(member)
            return b, data
        except (OSError, KeyError, zipfile.BadZipFile):
            continue
    return None, None


def _day(b):
    d = b["name"][len(PREFIX):-len(SUFFIX)]
    try:
        return time.strftime("%d %b %Y", time.strptime(d, "%Y-%m-%d"))
    except ValueError:
        return d


def _db_ok(path):
    try:
        c = sqlite3.connect(path)
        try:
            return c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            c.close()
    except sqlite3.DatabaseError:
        return False


def blob_ok(data):
    """A database from an uploaded backup, checked before it replaces the current one."""
    with tempfile.TemporaryDirectory() as td:
        tmp = os.path.join(td, "check.db")
        with open(tmp, "wb") as f:
            f.write(data)
        return data.startswith(b"SQLite format 3") and _db_ok(tmp)


def _set_aside(path):
    """Keep a damaged file (renamed) instead of deleting it, in case it's needed later."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.replace(path + suffix, f"{path}.damaged-{stamp}{suffix}")


def clear_shm(d):
    """Delete the database's shared-memory file (scanarr.db-shm) before anything opens the database.
    It's only an index into the -wal file and SQLite rebuilds it. A stale or damaged one (e.g. the container
    was stopped mid-write on a Windows folder mounted into Docker) makes the process die with a bus error
    (exit 135) the moment the database is opened. At start nothing else has it open, so this is safe."""
    shm = d + "-shm"
    try:
        if os.path.exists(shm):
            os.remove(shm)
    except OSError as e:
        log.warning("couldn't remove %s: %s", shm, e)


def startup_check():
    """Run before anything opens the settings or the database. A file damaged by a power cut is set
    aside and the newest automatic backup is put back; with no backup, Scanarr starts fresh."""
    msgs = []
    s = config.SETTINGS_FILE
    if os.path.exists(s):
        try:
            with open(s, encoding="utf-8") as f:
                if not config.valid(json.load(f)):
                    raise ValueError("not a settings file")
        except (ValueError, UnicodeDecodeError):
            _set_aside(s)
            b, data = _latest_with("settings.json")
            if data:
                with open(s, "wb") as f:
                    f.write(data)
                msgs.append(f"Settings were damaged and have been restored from the backup of {_day(b)}.")
            else:
                msgs.append("Settings were damaged and no backup was found: Scanarr started with default settings. "
                            "Restore a backup in Settings -> Backup if you have one.")
    d = db_path()
    clear_shm(d)
    if os.path.exists(d) and not _db_ok(d):
        _set_aside(d)
        b, data = _latest_with("scanarr.db")
        if data:
            with open(d, "wb") as f:
                f.write(data)
            msgs.append(f"The history database was damaged and has been restored from the backup of {_day(b)}.")
        else:
            msgs.append("The history database was damaged and no backup was found: history starts empty. Your files are not affected.")
    for m in msgs:
        log.error(m)
    _startup["messages"] = msgs
    return msgs


def startup_messages():
    return list(_startup["messages"])
