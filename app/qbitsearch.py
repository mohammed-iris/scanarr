"""Search with qBittorrent's own search plugins - the "QBit" source, and the fallback when Prowlarr is down.

Results come back in the same shape as Prowlarr's, so filters, the Best pick, "In library" and
downloading all work the same; each one is marked source "qbit", so it downloads into Temp/QBit.
Modes (setting qbit_search): off | fallback (default: only when Prowlarr gives nothing because it's
unreachable or every indexer failed) | always (merged into every Prowlarr search).
"""
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

from . import indexers
from .qbit import QBit, QBitError

log = logging.getLogger("scanarr.qbitsearch")

QB_CATS = {"movies": "movies", "tv": "tv", "audio": "music", "books": "books", "games": "games",
           "software": "software", "all": "all"}
LABEL = {"movies": "Movies", "tv": "TV", "audio": "Audio", "books": "Books", "software": "PC", "games": "Console",
         "xxx": "Extras", "other": "Other"}
BTIH = re.compile(r"urn:btih:([A-Za-z0-9]{32,40})")


def _hash(link):
    m = BTIH.search(link or "")
    if not m:
        return ""
    v = m.group(1)
    if len(v) == 40:
        return v.lower()
    try:
        import base64
        return base64.b32decode(v.upper()).hex()
    except ValueError:
        return ""


def normalize(r, cat="all"):
    """One qBittorrent search result -> Scanarr's result shape. None if it can't be downloaded."""
    title = (r.get("fileName") or "").strip()
    link = r.get("fileUrl") or ""
    if not title or not link:
        return None
    h = _hash(link)
    if h and not link.startswith("magnet:"):
        link = f"magnet:?xt=urn:btih:{h}&dn={quote(title)}"
    pub = r.get("pubDate")
    try:
        pub_iso = datetime.fromtimestamp(int(pub), tz=timezone.utc).isoformat() if pub and int(pub) > 0 else None
    except (TypeError, ValueError, OverflowError, OSError):
        pub_iso = None
    seeders = max(int(r.get("nbSeeders") or 0), 0)
    engine = r.get("engineName") or re.sub(r"^https?://(www\.)?", "", r.get("siteUrl") or "").rstrip("/") or "qBittorrent"
    if cat in LABEL and cat != "all":
        kind = cat
    else:
        from .addtorrent import guess_kind       # from the name: "Film.2021.1080p" -> movies, "S01E02" -> tv
        kind = guess_kind(title)
    return {"title": title, "indexer": engine, "size": max(int(r.get("fileSize") or 0), 0), "seeders": seeders,
            "leechers": max(int(r.get("nbLeechers") or 0), 0), "published": pub_iso, "download": link,
            "torrent_url": "" if link.startswith("magnet:") else link, "category": LABEL.get(kind, "Other"),
            "infohash": h, "comments": indexers._web_link(r.get("descrLink")), "kind": kind, "source": "qbit"}


def search(cfg, query, cat="all", timeout=30.0, qb=None):
    """Run a search with every enabled plugin, wait for it (at most `timeout` s), return
    {"results": [...], "errors": [...], "plugins": [names]}."""
    own = qb is None
    qb = qb or QBit.from_cfg(cfg["qbit"])
    sid = None
    try:
        try:
            plugins = [p for p in qb.search_plugins() if p.get("enabled")]
        except QBitError as e:
            raise RuntimeError(f"qBittorrent's search isn't available: {e}") from e
        if not plugins:
            return {"results": [], "errors": [{"indexer": "QBit", "error": "no search plugins enabled in qBittorrent (Settings -> qBittorrent search plugins)"}],
                    "plugins": []}
        try:
            sid = qb.search_start(query, QB_CATS.get(cat, "all"))
        except QBitError as e:
            msg = str(e)
            if "409" in msg:
                msg = "qBittorrent can't search right now (too many searches running, or Python is missing in its container)"
            raise RuntimeError(msg) from e
        end = time.monotonic() + timeout
        status = {}
        while time.monotonic() < end:
            status = qb.search_status(sid)
            if status.get("status") == "Stopped":
                break
            time.sleep(1)
        data = qb.search_results(sid)
        out = [x for x in (normalize(r, cat) for r in data.get("results") or []) if x]
        errors = [] if status.get("status") == "Stopped" else \
            [{"indexer": "QBit", "error": f"plugins still searching after {timeout:g} s: showing what came back so far", "timeout": True}]
        return {"results": indexers.merge_duplicates(out), "errors": errors, "plugins": [p.get("name") for p in plugins]}
    finally:
        if sid is not None:
            try:
                qb.search_delete(sid)
            except Exception:
                pass
        if own:
            qb.close()


def prowlarr_down(idx, out, errors):
    """Prowlarr gave nothing because it isn't working (not because nothing matched)."""
    if not idx:
        return True
    if out and out.get("results"):
        return False
    failed = {e.get("indexer") for e in (out or {}).get("errors") or []}
    return bool(failed) and len(failed) >= len(idx)
