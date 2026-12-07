"""Torrent search with qBittorrent's own search plugins.

These plugins ARE the Torrent tab (since 1.9 there's no Prowlarr): Scanarr installs its own plugins for
Knaben, The Pirate Bay and YTS into qBittorrent and updates them daily (see PLUGIN_BASE). Any other
plugin you add in qBittorrent is searched too, and so are Torznab feeds you add in Settings.

Results come back in the same shape as Torznab ones, so filters, the Best pick, "In library" and
downloading all work the same; each one is marked source "qbit", so it downloads into Temp/QBit.
"""
import asyncio
import logging
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote

from . import indexers, naming
from .qbit import QBit, QBitError

log = logging.getLogger("scanarr.qbitsearch")

QB_CATS = {"movies": "movies", "tv": "tv", "audio": "music", "books": "books", "games": "games",
           "software": "software", "all": "all"}
LABEL = {"movies": "Movies", "tv": "TV", "audio": "Audio", "books": "Books", "software": "PC", "games": "Console",
         "xxx": "Extras", "other": "Other"}
BTIH = re.compile(r"urn:btih:([A-Za-z0-9]{32,40})")

# Scanarr's own plugins (the plugins/ folder of the repo). qBittorrent downloads them from here, so a fix for
# a site that changed reaches every install the next day, without a Scanarr release.
PLUGIN_BASE = os.environ.get("SCANARR_PLUGIN_BASE", "https://raw.githubusercontent.com/mohammed-iris/scanarr/main/plugins/")
CATALOGUE = {"knaben": "Knaben", "thepiratebay": "The Pirate Bay", "yts": "YTS"}   # plugin file name -> site
ALIASES = {"piratebay": "thepiratebay", "tpb": "thepiratebay"}
TEST_QUERY = "the"           # every site has results for it
UPDATE_EVERY = 24 * 3600


def plugin_name(indexer):
    """Wizard indexer id ("Knaben", "thepiratebay", "yts") -> Scanarr plugin name, or None if there's no plugin."""
    n = (indexer or "").strip().lower()
    n = ALIASES.get(n, n)
    return n if n in CATALOGUE else None


def wanted_plugins(cfg):
    """The plugins for the indexers picked in the setup wizard (all of them if none of those has a plugin)."""
    names = [plugin_name(i) for i in ((cfg.get("stack") or {}).get("indexers") or [])]
    return list(dict.fromkeys(n for n in names if n)) or list(CATALOGUE)


def plugin_url(name, cfg=None):
    return ((cfg or {}).get("plugin_base") or PLUGIN_BASE).rstrip("/") + f"/{name}.py"


def install_plugins(cfg, qb, names, wait=40):
    """Install Scanarr's plugins, or update them: qBittorrent only replaces a plugin with a newer version.
    Waits until qBittorrent lists them (it installs in the background). Returns {name: version or None}."""
    for n in names:
        qb.plugin_install(plugin_url(n, cfg))
    end = time.monotonic() + wait
    while True:
        have = {p.get("name"): p for p in qb.search_plugins()}
        if all(n in have for n in names) or time.monotonic() > end:
            break
        time.sleep(2)
    for n in names:
        if n in have and not have[n].get("enabled"):
            qb.plugin_enable(n, True)
    return {n: (have.get(n) or {}).get("version") for n in names}


def disable_others(qb):
    """Turn off every enabled plugin that isn't one of Scanarr's (they stay installed). Returns their names."""
    off = [p.get("name") for p in qb.search_plugins() if p.get("enabled") and p.get("name") not in CATALOGUE]
    for n in off:
        qb.plugin_enable(n, False)
    return off


def update_plugins(cfg, qb):
    """Daily: fetch newer versions of Scanarr's plugins that are installed (never re-adds one you removed),
    plus qBittorrent's own update check for any other plugins you added."""
    mine = [p.get("name") for p in qb.search_plugins() if p.get("name") in CATALOGUE]
    before = {p.get("name"): p.get("version") for p in qb.search_plugins()}
    for n in mine:
        qb.plugin_install(plugin_url(n, cfg))
    try:
        qb.plugins_update()
    except QBitError:
        pass
    time.sleep(5)
    after = {p.get("name"): p.get("version") for p in qb.search_plugins()}
    return {n: after[n] for n in after if n in before and after[n] != before[n]}


def plugin_indexers(cfg):
    """qBittorrent's search plugins as Scanarr indexers."""
    qb = QBit.from_cfg(cfg["qbit"])
    try:
        return [{"name": p.get("fullName") or p.get("name"), "plugin": p.get("name"), "url": f"qbit:{p.get('name')}",
                 "source": "qbit", "enabled": bool(p.get("enabled")), "version": p.get("version")}
                for p in qb.search_plugins()]
    finally:
        qb.close()


def test_plugin(qcfg, name, timeout=45):
    """Search with one plugin. None if it found something, else why not."""
    qb = QBit.from_cfg(qcfg)
    sid = None
    try:
        sid = qb.search_start(TEST_QUERY, "all", plugins=name)
        end = time.monotonic() + timeout
        status = {}
        while time.monotonic() < end:
            status = qb.search_status(sid)
            if status.get("status") == "Stopped":
                break
            time.sleep(1)
        n = len(qb.search_results(sid, limit=5).get("results") or [])
        if n:
            return None
        if status.get("status") != "Stopped":
            return f"no answer within {timeout} s"
        return "no results: the site may be down or blocked, or the plugin needs an update"
    finally:
        if sid is not None:
            try:
                qb.search_delete(sid)
            except Exception:
                pass
        qb.close()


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


def normalize(r, cat="all", names=None):
    """One qBittorrent search result -> Scanarr's result shape. None if it can't be downloaded.
    names: plugin name -> site name ("thepiratebay" -> "The Pirate Bay"), for the Indexer column."""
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
    engine = (names or {}).get(engine) or engine     # exact matches only: "piratebay" is not "thepiratebay"
    if cat in LABEL and cat != "all":
        kind = cat
    else:
        from .addtorrent import guess_kind       # from the name: "Film.2021.1080p" -> movies, "S01E02" -> tv
        kind = guess_kind(title)
    descr = r.get("descrLink") or ""
    if descr.endswith("#extras") or (kind != "xxx" and naming.looks_nsfw(title)):   # the site's adult category
        kind = "xxx"     # (Scanarr's plugins mark it: qBittorrent passes no category), or an adult name
    descr = descr[:-len("#extras")] if descr.endswith("#extras") else descr
    return {"title": title, "indexer": engine, "size": max(int(r.get("fileSize") or 0), 0), "seeders": seeders,
            "leechers": max(int(r.get("nbLeechers") or 0), 0), "published": pub_iso, "download": link,
            "torrent_url": "" if link.startswith("magnet:") else link, "category": LABEL.get(kind, "Other"),
            "infohash": h, "comments": indexers._web_link(descr), "kind": kind, "source": "qbit"}


MAX_JOBS = 4      # qBittorrent runs at most 5 searches at once; one is left for the watchlist
POLL = 0.5


def _site(names):
    return {"name": names, "status": "running", "count": 0, "seconds": None}


def search(cfg, query, cat="all", timeout=30.0, qb=None, progress=None, cancel=None):
    """Search with every enabled plugin: one qBittorrent search per site (at most MAX_JOBS; extra plugins
    share the last one), so each site's progress is known. Waits at most `timeout` s.
    progress: a list that gets one live entry per site {"name", "status": running|done|timeout|failed|cancelled,
    "count", "seconds"}. cancel: a threading.Event; set it to stop early (qBittorrent's searches are removed).
    Returns {"results": [...], "errors": [...], "plugins": [names]}."""
    own = qb is None
    qb = qb or QBit.from_cfg(cfg["qbit"])
    progress = progress if progress is not None else []
    jobs = []                       # (sid or None, progress entry)
    t0 = time.monotonic()
    try:
        try:
            plugins = [p for p in qb.search_plugins() if p.get("enabled")]
        except QBitError as e:
            raise RuntimeError(f"qBittorrent's search isn't available: {e}") from e
        if not plugins:
            return {"results": [], "errors": [{"indexer": "QBit", "error": "no search plugins enabled in qBittorrent (Settings -> qBittorrent search plugins)"}],
                    "plugins": []}
        label = {p.get("name"): p.get("fullName") or p.get("name") for p in plugins}
        groups = [[p.get("name")] for p in plugins[:MAX_JOBS - 1]]
        rest = [p.get("name") for p in plugins[MAX_JOBS - 1:]]
        if rest:
            groups.append(rest)
        for g in groups:
            entry = _site(label[g[0]] if len(g) == 1 else f"{len(g)} other plugins")
            progress.append(entry)
            try:
                sid = qb.search_start(query, QB_CATS.get(cat, "all"), plugins="|".join(g))
            except QBitError as e:
                msg = str(e)
                if "409" in msg:
                    msg = "qBittorrent can't start another search right now (too many running, or Python is missing in its container)"
                entry.update(status="failed", error=msg[:200])
                jobs.append((None, entry))
                continue
            jobs.append((sid, entry))
        if not any(sid is not None for sid, _ in jobs):
            raise RuntimeError(jobs[0][1].get("error") or "qBittorrent didn't start the search")
        end = t0 + timeout
        while any(e["status"] == "running" for _, e in jobs):
            if cancel is not None and cancel.is_set():
                for _, e in jobs:
                    if e["status"] == "running":
                        e["status"] = "cancelled"
                break
            for sid, e in jobs:
                if sid is None or e["status"] != "running":
                    continue
                try:
                    st = qb.search_status(sid)
                except QBitError:
                    continue
                e["count"] = int(st.get("total") or 0)
                if st.get("status") == "Stopped":
                    e.update(status="done", seconds=round(time.monotonic() - t0, 1))
            if time.monotonic() >= end:
                for _, e in jobs:
                    if e["status"] == "running":
                        e.update(status="timeout", seconds=round(time.monotonic() - t0, 1))
                break
            if any(e["status"] == "running" for _, e in jobs):
                time.sleep(POLL)
        names = dict(label)
        names.update({re.sub(r"^https?://(www\.)?", "", p.get("url") or "").rstrip("/"): p.get("fullName") for p in plugins if p.get("url")})
        out, errors = [], []
        for sid, e in jobs:
            if e["status"] == "failed":
                errors.append({"indexer": e["name"], "error": e.get("error") or "failed"})
                continue
            if sid is None or e["status"] == "cancelled":
                continue
            data = qb.search_results(sid)
            out += [x for x in (normalize(r, cat, names) for r in data.get("results") or []) if x]
            if e["status"] == "timeout":
                errors.append({"indexer": e["name"], "error": f"still searching after {timeout:g} s: showing what came back so far",
                               "timeout": True})
        return {"results": indexers.merge_duplicates(out), "errors": errors, "plugins": [p.get("name") for p in plugins]}
    finally:
        for sid, _ in jobs:
            if sid is not None:
                try:
                    qb.search_delete(sid)
                except Exception:
                    pass
        if own:
            qb.close()


async def search_torrents(cfg, q, cat="all", src="torrent", progress=None, cancel=None):
    """The Torrent tab (and the watchlist): qBittorrent's search plugins plus any Torznab feeds you added,
    merged. src="qbit": only the plugins. progress / cancel: see search(); feeds get one entry each.
    Raises RuntimeError when the search can't run at all."""
    q = q.strip()
    timeout = float(cfg.get("indexer_timeout") or 40)
    progress = progress if progress is not None else []

    async def plugins():
        return await asyncio.to_thread(search, cfg, q, cat, min(timeout, 45), None, progress, cancel)

    if src == "qbit":
        return dict(await plugins(), source="qbit")
    idx, errors = await indexers.all_indexers(cfg)
    feeds = [i for i in idx if i.get("source") != "qbit"]
    fp = [_site(i.get("name") or i["url"]) for i in feeds if i.get("enabled", True)]

    async def torznab():
        t0 = time.monotonic()
        progress.extend(fp)
        try:
            res = await indexers.search_all(feeds, q, cat, timeout=timeout)
        except Exception:
            for e in fp:
                e.update(status="failed", seconds=round(time.monotonic() - t0, 1))
            raise
        bad = {x.get("indexer") for x in res.get("errors") or []}
        for e in fp:
            e.update(status="failed" if e["name"] in bad else "done", seconds=round(time.monotonic() - t0, 1),
                     count=sum(1 for r in res.get("results") or [] if e["name"] in (r.get("sources") or [r.get("indexer")])))
        return res

    jobs = [plugins()] + ([torznab()] if feeds else [])
    got = await asyncio.gather(*jobs, return_exceptions=True)
    if isinstance(got[0], Exception) and not feeds:
        raise RuntimeError(str(got[0])[:300])
    out = {"results": [], "errors": list(errors), "slow": [], "source": "qbit"}
    for part in got:
        if isinstance(part, Exception):
            out["errors"].append({"indexer": "qBittorrent", "error": str(part)[:200]})
            continue
        out["results"] += part.get("results") or []
        out["errors"] += part.get("errors") or []
        out["slow"] += part.get("slow") or []
    out["results"] = indexers.merge_duplicates(out["results"])
    return out
