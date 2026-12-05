"""SQLite store: activity log, rename history (for undo), review queue, subtitle retries."""
import json
import os
import sqlite3
import threading
import time

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, ts REAL, torrent TEXT, status TEXT,
    target TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS renames(id INTEGER PRIMARY KEY, ts REAL, label TEXT, src TEXT, dst TEXT,
    subs TEXT, undone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY, ts REAL, label TEXT, hash TEXT, kind TEXT,
    reason TEXT, items TEXT, status TEXT DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS subs_pending(id INTEGER PRIMARY KEY, video TEXT, lang TEXT, meta TEXT,
    attempts INTEGER DEFAULT 0, next_try REAL, first_try REAL, ready_path TEXT);
CREATE TABLE IF NOT EXISTS library(key TEXT PRIMARY KEY, path TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS dircache(path TEXT PRIMARY KEY, mtime INTEGER, seen REAL, files TEXT, subdirs TEXT);
CREATE TABLE IF NOT EXISTS watch(id INTEGER PRIMARY KEY, query TEXT, cat TEXT, filters TEXT, created REAL,
    last_check REAL, seen TEXT, hits TEXT);
CREATE TABLE IF NOT EXISTS yt_jobs(id INTEGER PRIMARY KEY, ts REAL, url TEXT, video_id TEXT, mode TEXT,
    opts TEXT, title TEXT, status TEXT DEFAULT 'queued', progress REAL DEFAULT 0, speed TEXT, eta TEXT,
    error TEXT, attempts INTEGER DEFAULT 0, next_try REAL DEFAULT 0, dst TEXT, updated REAL);
CREATE INDEX IF NOT EXISTS renames_dst ON renames(dst);
CREATE INDEX IF NOT EXISTS activity_ts ON activity(ts);
CREATE INDEX IF NOT EXISTS renames_ts ON renames(ts);
CREATE INDEX IF NOT EXISTS subs_video ON subs_pending(video, lang);
CREATE INDEX IF NOT EXISTS yt_status ON yt_jobs(status, next_try);
CREATE TABLE IF NOT EXISTS learned (id INTEGER PRIMARY KEY, key TEXT UNIQUE, kind TEXT, title TEXT, year INTEGER,
    language TEXT, tmdb_id INTEGER, source TEXT, ts REAL);
"""


_local = threading.local()
_ready_paths = set()
_gen = [0]  # bumped when the database file is replaced (restore), so every thread reconnects


def _conn():
    """One connection per thread, created once; schema set up once per database file."""
    path = os.path.join(config.CONFIG_DIR, "scanarr.db")
    if getattr(_local, "gen", None) != _gen[0]:
        for old in getattr(_local, "conns", {}).values():
            try:
                old.close()
            except Exception:
                pass
        _local.conns, _local.gen = {}, _gen[0]
    c = getattr(_local, "conns", {}).get(path)
    if c is not None and os.path.exists(path):
        return c
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    c = sqlite3.connect(path, timeout=15)
    c.row_factory = sqlite3.Row
    if path not in _ready_paths or not os.path.exists(path):
        c.execute("PRAGMA journal_mode=WAL")  # readers don't block the background writer
        c.executescript(SCHEMA)
        try:  # databases created by an earlier version
            c.execute("ALTER TABLE subs_pending ADD COLUMN ready_path TEXT")
        except sqlite3.OperationalError:
            pass
        _ready_paths.add(path)
    if not hasattr(_local, "conns"):
        _local.conns = {}
    _local.conns[path] = c
    return c


def restore_from_bytes(blob):
    """Replace the whole database with a backup, safely, while the app keeps running."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tmp = os.path.join(td, "restore.db")
        with open(tmp, "wb") as f:
            f.write(blob)
        src = sqlite3.connect(tmp)
        try:
            with _lock:
                live = _conn()
                src.backup(live)   # online backup API: consistent, WAL-aware
                live.commit()
        finally:
            src.close()
    reset_connections()


def reset_connections():
    """After a restore replaces the database file: every thread reconnects on its next query."""
    with _lock:
        _gen[0] += 1
        _ready_paths.clear()


def _q(sql, args=(), one=False):
    with _lock, _conn() as c:
        cur = c.execute(sql, args)
        if sql.lstrip().upper().startswith(("SELECT",)):
            rows = [dict(r) for r in cur.fetchall()]
            return (rows[0] if rows else None) if one else rows
        return cur.lastrowid


# activity
def log(torrent, status, target="", message=""):
    _q("INSERT INTO activity(ts, torrent, status, target, message) VALUES(?,?,?,?,?)",
       (time.time(), torrent, status, target, message))


def recent(limit=300):
    return _q("SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,))


def prune(log_days, renames_days, now=None):
    """Delete old history so the database can't grow forever. 0 = keep. The Log keeps at least 30 days
    (Downloads -> Completed is built from it). Pending and dismissed reviews are never deleted. Returns rows removed."""
    now = now if now is not None else time.time()
    removed = 0
    with _lock, _conn() as c:
        if log_days:
            cut = now - max(30, int(log_days)) * 86400
            removed += c.execute("DELETE FROM activity WHERE ts < ?", (cut,)).rowcount
            # finished reviews only: pending ones still need you, dismissed ones keep Unsorted files from coming back
            removed += c.execute("DELETE FROM reviews WHERE ts < ? AND status = 'done'", (cut,)).rowcount
        if renames_days:
            cut = now - max(1, int(renames_days)) * 86400
            removed += c.execute("DELETE FROM renames WHERE ts < ?", (cut,)).rowcount
    return removed


def clear_history():
    """Clear log: forget every download name - the Log (also the finished list in Downloads) and the
    Renamed history (so those renames can't be undone any more). Pending and dismissed reviews stay:
    they're still waiting for you or keep Unsorted files from coming back. Returns rows removed."""
    with _lock:
        with _conn() as c:
            n = (c.execute("DELETE FROM activity").rowcount + c.execute("DELETE FROM renames").rowcount
                 + c.execute("DELETE FROM reviews WHERE status = 'done'").rowcount
                 + c.execute("DELETE FROM yt_jobs WHERE status NOT IN ('queued', 'downloading')").rowcount)
        c = _conn()
        c.execute("VACUUM")                          # rewrite the file, so the old names don't linger in free space
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # and empty the write-ahead log, which can hold them too
    return n


# renames (undo)
def add_rename(label, src, dst, subs):
    return _q("INSERT INTO renames(ts, label, src, dst, subs) VALUES(?,?,?,?,?)",
              (time.time(), label, src, dst, json.dumps(subs)))


def renames(limit=300):
    rows = _q("SELECT * FROM renames ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["subs"] = json.loads(r["subs"] or "[]")
    return rows


def get_rename(rid):
    r = _q("SELECT * FROM renames WHERE id=?", (rid,), one=True)
    if r:
        r["subs"] = json.loads(r["subs"] or "[]")
    return r


def set_rename_subs(rid, subs):
    _q("UPDATE renames SET subs=? WHERE id=?", (json.dumps(subs), rid))


def mark_undone(rid):
    _q("UPDATE renames SET undone=1 WHERE id=?", (rid,))


def library_has(dst):
    return _q("SELECT id FROM renames WHERE dst=? AND undone=0", (dst,), one=True) is not None


# review queue
def add_review(label, h, kind, reason, items):
    existing = _q("SELECT id FROM reviews WHERE hash=? AND status='pending'", (h,), one=True) if h else None
    if existing:
        return existing["id"]
    return _q("INSERT INTO reviews(ts, label, hash, kind, reason, items) VALUES(?,?,?,?,?,?)",
              (time.time(), label, h, kind, reason, json.dumps(items)))


def update_review(rid, kind, reason, items, label=None):
    if label is None:
        _q("UPDATE reviews SET kind=?, reason=?, items=? WHERE id=?", (kind, reason, json.dumps(items), rid))
    else:
        _q("UPDATE reviews SET kind=?, reason=?, items=?, label=? WHERE id=?", (kind, reason, json.dumps(items), label, rid))


def reviews(status="pending"):
    rows = _q("SELECT * FROM reviews WHERE status=? ORDER BY id DESC", (status,))
    for r in rows:
        r["items"] = json.loads(r["items"])
    return rows


def get_review(rid):
    r = _q("SELECT * FROM reviews WHERE id=?", (rid,), one=True)
    if r:
        r["items"] = json.loads(r["items"])
    return r


def set_review_status(rid, status):
    _q("UPDATE reviews SET status=? WHERE id=?", (status, rid))


def review_exists_for(path):
    """True if a pending OR dismissed review covers this file (Unsorted folder), so it isn't re-queued."""
    return path in reviewed_paths()


def reviewed_paths():
    """Every file covered by a pending or dismissed review - read once per Unsorted pass, not once per file."""
    rows = _q("SELECT items FROM reviews WHERE status IN ('pending','dismissed')")
    return {i.get("src") for r in rows for i in json.loads(r["items"] or "[]")}


# subtitle retries
def queue_sub(video, lang, meta, delay=86400):
    if _q("SELECT id FROM subs_pending WHERE video=? AND lang=?", (video, lang), one=True):
        return
    now = time.time()
    _q("INSERT INTO subs_pending(video, lang, meta, next_try, first_try) VALUES(?,?,?,?,?)",
       (video, lang, json.dumps(meta), now + delay, now))


def due_subs():
    """Subtitles still to search for (network only - no disk)."""
    rows = _q("SELECT * FROM subs_pending WHERE ready_path IS NULL AND next_try<=?", (time.time(),))
    for r in rows:
        r["meta"] = json.loads(r["meta"] or "{}")
    return rows


def sub_retry_later(sid, delay=86400):
    _q("UPDATE subs_pending SET attempts=attempts+1, next_try=? WHERE id=?", (time.time() + delay, sid))


def drop_sub(sid):
    _q("DELETE FROM subs_pending WHERE id=?", (sid,))


def move_subs_queue(old_video, new_video):
    _q("UPDATE subs_pending SET video=? WHERE video=?", (new_video, old_video))


def pending_subs_count():
    return _q("SELECT COUNT(*) AS n FROM subs_pending", one=True)["n"]


def sub_ready(sid, staged_path):
    _q("UPDATE subs_pending SET ready_path=? WHERE id=?", (staged_path, sid))


def ready_subs():
    """Subtitles already downloaded to the SSD, waiting for the HDD to be awake."""
    rows = _q("SELECT * FROM subs_pending WHERE ready_path IS NOT NULL")
    for r in rows:
        r["meta"] = json.loads(r["meta"] or "{}")
    return rows


# library index (kept on the SSD so "already in library" never has to read the HDD)
def _key(path):
    return os.path.splitext(os.path.normcase(os.path.normpath(path)))[0]


def library_add(path):
    _q("INSERT OR REPLACE INTO library(key, path, ts) VALUES(?,?,?)", (_key(path), path, time.time()))


def library_remove(path):
    _q("DELETE FROM library WHERE key=?", (_key(path),))


def library_replace(paths):
    with _lock, _conn() as c:
        c.execute("DELETE FROM library")
        c.executemany("INSERT OR REPLACE INTO library(key, path, ts) VALUES(?,?,?)",
                      [(_key(p), p, time.time()) for p in paths])


def library_remove_under(folder):
    f = os.path.normcase(os.path.normpath(folder)).rstrip("\\/") + os.sep
    _q("DELETE FROM library WHERE key >= ? AND key < ?", (f, f + "\U0010ffff"))


def library_count():
    r = _q("SELECT COUNT(*) AS n FROM library", one=True)
    return r["n"] if r else 0


# per-folder listing cache: rescans only re-read folders whose modified time changed
def dircache_all():
    return {r["path"]: (r["mtime"], r["seen"], json.loads(r["files"]), json.loads(r["subdirs"]))
            for r in _q("SELECT * FROM dircache")}


def dircache_replace(entries):
    with _lock, _conn() as c:
        c.execute("DELETE FROM dircache")
        c.executemany("INSERT INTO dircache(path, mtime, seen, files, subdirs) VALUES(?,?,?,?,?)",
                      [(p, m, seen, json.dumps(f), json.dumps(sd)) for p, (m, seen, f, sd) in entries.items()])


def library_find(target, root=None):
    """Exact file (any extension) or, for a folder target, anything inside it. With root (the Movies or
    TV folder) a copy one folder deeper also counts: Movies/<Language>/Title (Year)/... is the same film."""
    hit = _library_find(target)
    if hit or not root:
        return hit
    rel = os.path.relpath(target, root)
    if rel.startswith(".."):
        return None
    r = os.path.normcase(os.path.normpath(root)).rstrip("\\/") + os.sep
    relk = os.path.splitext(os.path.normcase(os.path.normpath(rel)))[0]
    esc = lambda x: x.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    row = _q("SELECT path FROM library WHERE key >= ? AND key < ? AND (key LIKE ? ESCAPE '\\' OR key LIKE ? ESCAPE '\\') LIMIT 1",
             (r, r + "\U0010ffff", esc(r) + "%" + esc(os.sep + relk), esc(r) + "%" + esc(os.sep + relk + os.sep) + "%"), one=True)
    return row["path"] if row else None


def library_show_dir(root, show):
    """The folder an existing show already lives in (TV/Show or TV/<Language>/Show), from the SSD index."""
    r = os.path.normcase(os.path.normpath(root)).rstrip("\\/") + os.sep
    sk = os.path.normcase(show)
    esc = lambda x: x.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    # only rows under TV/<show>/ or TV/<one folder>/<show>/ - SQLite filters, Python just confirms
    rows = _q("SELECT path FROM library WHERE key >= ? AND key < ? AND key LIKE ? ESCAPE '\\'",
              (r, r + "\U0010ffff", esc(r) + "%" + esc(sk + os.sep) + "%"))
    for row in rows:
        parts = os.path.relpath(row["path"], root).split(os.sep)
        for depth in (0, 1):
            if len(parts) > depth + 1 and os.path.normcase(parts[depth]) == os.path.normcase(show):
                return os.path.join(root, *parts[:depth + 1])
    return None


def _library_find(target):
    k = _key(target)
    r = _q("SELECT path FROM library WHERE key=?", (k,), one=True)
    if r:
        return r["path"]
    folder = os.path.normcase(os.path.normpath(target)).rstrip("\\/") + os.sep
    # range on the primary key (uses the index; LIKE would read the whole table)
    r = _q("SELECT path FROM library WHERE key >= ? AND key < ? LIMIT 1", (folder, folder + "\U0010ffff"), one=True)
    return r["path"] if r else None


def kv_get(k, default=None):
    r = _q("SELECT v FROM kv WHERE k=?", (k,), one=True)
    return r["v"] if r else default


def kv_set(k, v):
    _q("INSERT OR REPLACE INTO kv(k, v) VALUES(?,?)", (k, str(v)))


# watchlist
def _wrow(r):
    if r:
        r["filters"] = json.loads(r["filters"] or "{}")
        r["seen"] = json.loads(r["seen"] or "[]")
        r["hits"] = json.loads(r["hits"] or "[]")
    return r


def watch_add(query, cat, filters, seen):
    return _q("INSERT INTO watch(query, cat, filters, created, last_check, seen, hits) VALUES(?,?,?,?,?,?,?)",
              (query, cat, json.dumps(filters), time.time(), time.time(), json.dumps(list(dict.fromkeys(seen))), "[]"))


def watches():
    return [_wrow(r) for r in _q("SELECT * FROM watch ORDER BY id DESC")]


def watch_get(wid):
    return _wrow(_q("SELECT * FROM watch WHERE id=?", (wid,), one=True))


def watch_update(wid, seen=None, hits=None, checked=True):
    w = watch_get(wid)
    if not w:
        return
    _q("UPDATE watch SET seen=?, hits=?, last_check=? WHERE id=?",
       (json.dumps(list(dict.fromkeys(seen if seen is not None else w["seen"]))),
        json.dumps(hits if hits is not None else w["hits"]),
        time.time() if checked else w["last_check"], wid))


def watch_delete(wid):
    _q("DELETE FROM watch WHERE id=?", (wid,))


def kv_json(k, default=None):
    v = kv_get(k)
    try:
        return json.loads(v) if v else default
    except ValueError:
        return default


def kv_set_json(k, v):
    kv_set(k, json.dumps(v))


# YouTube / yt-dlp download queue
YT_FIELDS = ("status", "progress", "speed", "eta", "error", "attempts", "next_try", "dst", "title")


def _yrow(r):
    if not r:
        return None
    d = dict(r)
    d["opts"] = json.loads(d.get("opts") or "{}")
    return d


def yt_add(url, mode, opts, title="", video_id=None):
    now = time.time()
    with _lock, _conn() as c:
        cur = c.execute("INSERT INTO yt_jobs(ts, url, video_id, mode, opts, title, status, updated) VALUES(?,?,?,?,?,?,?,?)",
                        (now, url, video_id, mode, json.dumps(opts or {}), title or "", "queued", now))
        return cur.lastrowid


def yt_get(jid):
    return _yrow(_q("SELECT * FROM yt_jobs WHERE id=?", (jid,), one=True))


def yt_list(limit=300):
    return [_yrow(r) for r in _q("SELECT * FROM yt_jobs ORDER BY CASE status WHEN 'downloading' THEN 0 "
                                  "WHEN 'queued' THEN 1 ELSE 2 END, id DESC LIMIT ?", (limit,))]


def yt_update(jid, **f):
    f = {k: v for k, v in f.items() if k in YT_FIELDS}
    if not f:
        return
    f["updated"] = time.time()
    _q(f"UPDATE yt_jobs SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), jid))


def yt_next(now=None):
    now = now if now is not None else time.time()
    return _yrow(_q("SELECT * FROM yt_jobs WHERE status='queued' AND next_try <= ? ORDER BY id LIMIT 1", (now,), one=True))


def yt_remove(jid):
    _q("DELETE FROM yt_jobs WHERE id=? AND status != 'downloading'", (jid,))


def yt_active_ids():
    """Video ids already queued, downloading or done (so a CSV or playlist doesn't add them twice)."""
    return {r["video_id"] for r in _q("SELECT video_id FROM yt_jobs WHERE video_id IS NOT NULL AND status IN "
                                      "('queued', 'downloading', 'done')")}


def yt_reset_stuck():
    """After a restart nothing is downloading any more: put those back in the queue."""
    _q("UPDATE yt_jobs SET status='queued', progress=0, speed=NULL, eta=NULL WHERE status='downloading'")


# ---------------------------------------------------------------- learned names (your corrections, reused)
def learn(key, kind=None, title=None, year=None, language=None, tmdb_id=None, source="you"):
    """key: 'studio:<first word>' or 'title:<name as read from releases>'."""
    if not key:
        return
    _q("INSERT INTO learned(key, kind, title, year, language, tmdb_id, source, ts) VALUES(?,?,?,?,?,?,?,?) "
       "ON CONFLICT(key) DO UPDATE SET kind=excluded.kind, title=excluded.title, year=excluded.year, "
       "language=excluded.language, tmdb_id=excluded.tmdb_id, source=excluded.source, ts=excluded.ts",
       (key, kind, title, year, language, tmdb_id, source, time.time()))


def learned_all():
    return _q("SELECT * FROM learned ORDER BY key")


def learned_get(key):
    return _q("SELECT * FROM learned WHERE key=?", (key,), one=True) if key else None


def learned_delete(lid):
    _q("DELETE FROM learned WHERE id=?", (lid,))
