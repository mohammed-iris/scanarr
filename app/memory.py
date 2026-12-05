"""Scanarr's memory: what it learns from your choices, used behind the scenes to decide better next time.

One plain JSON file in the Config folder (scanarr-memory.json), easy to open, back up or hand to an AI chat:
  rules      - "studio:mylflabs" -> NSFW, "title:kumbalangi nights" -> Kumbalangi Nights (2019, TMDb id)
  organized  - one entry per item you organized: original name, type, title, year, language, studio, where it went
Clear log doesn't touch it. If it ever gets big, delete the file; Scanarr starts a new one.
"""
import json
import os
import threading
import time

from . import config, naming

FILE_NAME = "scanarr-memory.json"
_lock = threading.Lock()
_cache = {"mtime": None, "data": None}


def path():
    return os.path.join(config.CONFIG_DIR, FILE_NAME)


def _empty():
    return {"about": "Scanarr memory: rules learned from your choices, and a record of what you organized. "
                     "Safe to delete; Scanarr starts a new file.", "version": 1, "rules": {}, "organized": []}


def _load():
    p = path()
    try:
        m = os.path.getmtime(p)
    except OSError:
        _cache.update(mtime=None, data=_empty())
        return _cache["data"]
    if _cache["mtime"] != m or _cache["data"] is None:
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict):
                raise ValueError
            d.setdefault("rules", {})
            d.setdefault("organized", [])
        except (OSError, ValueError):
            d = _empty()
        _cache.update(mtime=m, data=d)
    return _cache["data"]


def _save(d):
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    _cache.update(mtime=os.path.getmtime(p), data=d)


def rule(key):
    if not key:
        return None
    with _lock:
        return (_load().get("rules") or {}).get(key)


def similar(key, threshold=0.8):
    """A remembered title close to this one ('title:godfather malayalam' ~ 'title:godfather'): the rule, or None.
    Word overlap, and the first word must match, so short common words don't pair up unrelated films."""
    if not key or not key.startswith("title:"):
        return None
    words = key[6:].split()
    if not words:
        return None
    best, best_s = None, 0.0
    with _lock:
        rules = dict(_load().get("rules") or {})
    for k, v in rules.items():
        if not k.startswith("title:") or not v.get("title"):
            continue
        other = k[6:].split()
        if not other or other[0] != words[0]:
            continue
        s = len(set(words) & set(other)) / len(set(words) | set(other))
        if s >= threshold and s > best_s:
            best, best_s = v, s
    return best


def learn(key, **fields):
    """Remember one rule. Fields: kind, title, year, language, tmdb_id."""
    if not key:
        return
    with _lock:
        d = _load()
        d["rules"][key] = {k: v for k, v in fields.items() if v not in (None, "")} | {"learned": time.strftime("%Y-%m-%d")}
        _save(d)


def record(entry):
    """One organized item (what came in, what it became)."""
    with _lock:
        d = _load()
        d["organized"].append({"date": time.strftime("%Y-%m-%d %H:%M"), **{k: v for k, v in entry.items() if v not in (None, "", [])}})
        _save(d)


def record_review(r, cfg):
    """After Organize: remember what an item became; NSFW studios are learned so the next release goes to Extras."""
    try:
        root = config.completed_dir(cfg)
    except Exception:
        root = ""
    info = next((it.get("info") for it in r["items"] if it.get("info")), {}) or {}
    studio_key = naming.studio_key(r["label"])
    if r["kind"] == "xxx" and studio_key and not rule(studio_key):
        learn(studio_key, kind="xxx")
    record({"original": r["label"], "type": {"movies": "movie", "tv": "tv", "xxx": "nsfw"}.get(r["kind"], r["kind"]),
            "title": info.get("title"), "year": info.get("year"), "language": info.get("language"),
            "season": info.get("season"), "tmdb_id": info.get("tmdb_id"),
            "studio": studio_key[7:] if studio_key and r["kind"] == "xxx" else None,
            "files": [os.path.relpath(it["dst"], root).replace(os.sep, "/") if root else it["dst"] for it in r["items"]]})


def info():
    p = path()
    try:
        size = os.path.getsize(p)
    except OSError:
        size = 0
    with _lock:
        d = _load()
        return {"path": p, "size": size, "rules": len(d.get("rules") or {}), "organized": len(d.get("organized") or [])}
