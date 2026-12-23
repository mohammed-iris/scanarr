"""Scanarr: one search across torrent sites (qBittorrent's search plugins) and YouTube, send to qBittorrent,
clean renames + subtitles for movies and TV, per-type folders for everything else."""
import asyncio
import copy
import json
import logging
import os
import re
import threading
import time

import httpx
from contextlib import asynccontextmanager

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import activity, addtorrent, auth, backups, config, folderguard, folders, indexers, library, memory, qbitsearch, subtitles, youtube, naming, processor, proxy, watch
from .qbit import QBit, QBitError

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("scanarr")
# httpx logs every request at INFO, including URLs that carry API keys: keep it quiet
for _n in ("httpx", "httpcore"):
    logging.getLogger(_n).setLevel(logging.WARNING)

STATIC = os.path.join(os.path.dirname(__file__), "static")
_wake = asyncio.Event()
SECRET_MASK = "••••••••"
SECRETS = [("qbit", "password"), ("qbit", "api_key"),
           ("opensubtitles", "api_key"), ("opensubtitles", "password"), (None, "tmdb_api_key"),
           ("lookup", "omdb_key"), ("auth", "password")]
_status = {"last_run": None, "last_error": None}
_manual = {"flag": False}
_loop = {"loop": None}


def wake(manual=False):
    """Wake the background worker now. Safe to call from any thread (sync endpoints run in a thread pool)."""
    if manual:
        _manual["flag"] = True
    loop = _loop["loop"]
    if loop is not None and loop.is_running():
        loop.call_soon_threadsafe(_wake.set)


async def _worker():
    while True:
        cfg = config.load()
        manual, _manual["flag"] = _manual["flag"], False
        try:
            n = await asyncio.to_thread(processor.run_once, cfg, manual)
            _status.update(last_run=time.time(), last_error=None)
            if n:
                log.info("processed %d item(s)", n)
        except (QBitError, folders.FoldersUnavailable) as e:
            _status.update(last_run=time.time(), last_error=str(e))
            log.warning("%s", e)
        except Exception as e:
            _status.update(last_run=time.time(), last_error=str(e))
            log.exception("worker run failed")
        try:
            await watch.due(cfg)  # internet only
        except Exception:
            log.exception("watchlist check failed")
        try:
            await asyncio.wait_for(_wake.wait(), timeout=max(int(cfg.get("poll_seconds", 30)), 10))
        except asyncio.TimeoutError:
            pass
        _wake.clear()


@asynccontextmanager
async def lifespan(_app):
    backups.startup_check()          # a settings file or database damaged by a power cut: restore from backup
    auth.ensure(announce=True)
    _loop["loop"] = asyncio.get_running_loop()
    task = asyncio.create_task(_worker())
    sync = asyncio.create_task(_sync_updater())
    tests = asyncio.create_task(_test_indexers_periodically())
    youtube.start_worker()           # YouTube downloads: one at a time, in its own thread
    yield
    task.cancel()
    sync.cancel()
    tests.cancel()
    await asyncio.to_thread(activity.close_all)     # leave the database tidy for the next start


async def _sync_updater():
    """A minute after start: bring the updater to this version if it's behind (it restarts itself)."""
    await asyncio.sleep(60)
    from . import updates
    await asyncio.to_thread(updates.sync_updater)


async def _test_indexers_periodically():
    """Test every indexer 90 s after start, then every indexer_test_hours (default 6; 0 = off)."""
    await asyncio.sleep(90)
    while True:
        cfg = config.load()
        hours = float(cfg.get("indexer_test_hours") or 0)
        if hours > 0:
            try:
                idx, _ = await indexers.all_indexers(cfg)
                await indexers.test_many([i for i in idx if i.get("enabled", True)])
            except Exception:
                pass
        await asyncio.sleep(max(hours, 1) * 3600 if hours > 0 else 3600)


app = FastAPI(title="Scanarr", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)  # ~4x smaller pages, nicer on mobile
app.mount("/static", StaticFiles(directory=STATIC), name="static")

OPEN_EXACT = {"/login", "/api/login"}

# Scanarr's pages use inline scripts, so script-src allows them; everything else stays on this server.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob: https: http:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'self'")


@app.exception_handler(QBitError)
@app.exception_handler(folders.FoldersUnavailable)
async def qbit_error(_request: Request, exc: Exception):
    return JSONResponse({"detail": str(exc)[:300]}, status_code=502)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """Never a bare "Internal Server Error": the page can show this, and the log has the details."""
    log.error("%s %s failed", request.method, request.url.path, exc_info=exc)
    return JSONResponse({"detail": "Something went wrong. Check the Scanarr log."}, status_code=500)


@app.middleware("http")
async def require_login(request: Request, call_next):
    p = request.url.path
    if p not in OPEN_EXACT and not p.startswith("/static/") and not auth.valid(request.cookies.get(auth.COOKIE)):
        if p.startswith("/api/"):
            return JSONResponse({"detail": "login required"}, status_code=401)
        if p in ("/", "/share") and request.url.query:  # e.g. a magnet link from the phone: keep it through the login
            from urllib.parse import quote
            return RedirectResponse("/login?next=" + quote(f"{p}?{request.url.query}", safe=""))
        return RedirectResponse("/login")
    resp = await call_next(request)
    if not p.startswith("/qbit"):                 # qBittorrent sends its own
        resp.headers.setdefault("Content-Security-Policy", CSP)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


def _set_session(resp, request, a):
    resp.set_cookie(auth.COOKIE, auth.make_token(a), max_age=auth.MAX_AGE, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https")


def _text(payload, key, what=None):
    """A text field from the page. Missing (when `what` is given) or not text = 400 with a message."""
    v = payload.get(key)
    if v is not None and not isinstance(v, str):
        raise HTTPException(400, f"{what or key} must be text.")
    v = (v or "").strip()
    if what and not v:
        raise HTTPException(400, f"{what} is missing.")
    return v


def _ints(payload, key):
    try:
        return [int(x) for x in payload.get(key) or []]
    except (TypeError, ValueError):
        raise HTTPException(400, f"{key} must be a list of numbers.")


def _qb():
    return QBit.from_cfg(config.load()["qbit"])


def free_space(cfg, qb=None):
    """Free bytes per folder without touching the HDD: Completed from qBit's own report,
    Temp (SSD) directly."""
    out = {}
    own = qb is None
    qb = qb or _qb()
    try:
        out["completed"] = qb.free_space()
    except Exception:
        out["completed"] = None
    finally:
        if own:
            qb.close()
    t = cfg["folders"].get("temp")
    if t:
        try:
            out["temp"] = processor.free_bytes(t)
        except OSError:
            out["temp"] = None
    return out


def _qpath(cfg, p):
    """Scanarr path -> qBittorrent path (only differs when a path map is set)."""
    return config.unmap_path(p, cfg.get("path_map")) if p else p


def _cfg_with_folders():
    cfg = config.load()
    try:
        folders.attach(cfg)
    except folders.FoldersUnavailable as e:
        raise HTTPException(502, str(e))
    return cfg


# ---------------- single sign-on gateway to qBittorrent ----------------
_METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]


@app.api_route("/qbit", methods=_METHODS, include_in_schema=False)
@app.api_route("/qbit/{path:path}", methods=_METHODS, include_in_schema=False)
async def qbit_gateway(request: Request, path: str = ""):
    return await proxy.http_proxy("qbit", request, path)


@app.websocket("/qbit/{path:path}")
async def qbit_ws(ws: WebSocket, path: str):
    await proxy.ws_proxy("qbit", ws, path)


# ---------------- pages & login ----------------
@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/login")
def login_page():
    return FileResponse(os.path.join(STATIC, "login.html"))


_fails = {}  # client ip -> [timestamps of recent failed logins]
_fails_lock = threading.Lock()
FAIL_WINDOW, FAIL_LIMIT = 300, 5


def _login_attempt(ip, now):
    """Count this try before checking it, so many at once can't slip past the limit. False = blocked."""
    with _fails_lock:
        for k in [k for k, ts in _fails.items() if now - ts[-1] >= FAIL_WINDOW]:
            del _fails[k]
        recent = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW]
        if len(recent) >= FAIL_LIMIT:
            return False
        _fails[ip] = recent + [now]
        return True


@app.post("/api/login")
def login(request: Request, payload: dict = Body(...)):
    ip = request.client.host if request.client else "?"
    user, pw = payload.get("username"), payload.get("password")
    if not isinstance(user, str) or not isinstance(pw, str):
        raise HTTPException(400, "Enter a username and password.")
    if not _login_attempt(ip, time.time()):
        raise HTTPException(429, "Too many wrong attempts - wait 5 minutes (the login is in the Scanarr log).")
    a = auth.check_login(user, pw)
    if not a:
        time.sleep(1)  # slow down guessing
        raise HTTPException(401, "Wrong username or password")
    with _fails_lock:
        _fails.pop(ip, None)
    r = JSONResponse({"ok": True})
    _set_session(r, request, a)
    return r


@app.post("/api/logout")
def logout():
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.COOKIE)
    return r


# ---------------- search ----------------
@app.get("/api/indexers")
async def list_indexers(refresh: bool = False):
    if refresh:
        indexers.clear_plugin_cache()
    idx, errors = await indexers.all_indexers(config.load())
    return {"indexers": [{"name": i["name"], "source": i["source"]} for i in idx], "errors": errors}


@app.get("/api/search")
async def search(q: str, cat: str = "all", src: str = "torrent"):
    """The Torrent tab: qBittorrent's search plugins plus any Torznab feeds you added (see
    qbitsearch.search_torrents). src=qbit: only the plugins. Apps before 1.9 send "prowlarr" = "torrent"."""
    cfg = config.load()
    try:
        out = await qbitsearch.search_torrents(cfg, q, cat, "qbit" if src == "qbit" else "torrent")
    except RuntimeError as e:
        raise HTTPException(502, str(e)[:300])
    indexers.annotate(out["results"], cfg.get("prefs") or {})
    await asyncio.to_thread(_mark_library, out["results"], cfg)
    return out


# A search the page can follow: start it, then ask for its progress (each site: searching / done, how many
# results so far, how long). Starting a new one cancels the one before, so an older search can never
# answer after a newer one.
SEARCHES = {}                 # id -> job
_search_seq = [0]


async def _run_search(job, cfg):
    try:
        out = await qbitsearch.search_torrents(cfg, job["q"], job["cat"], progress=job["sites"], cancel=job["cancel"])
        if job["cancel"].is_set():
            return
        indexers.annotate(out["results"], cfg.get("prefs") or {})
        await asyncio.to_thread(_mark_library, out["results"], cfg)
        job["result"] = out
    except Exception as e:
        job["error"] = str(e)[:300]
    finally:
        job["done"], job["seconds"] = True, round(time.monotonic() - job["t0"], 1)


@app.post("/api/search/start")
async def search_start(payload: dict = Body(...)):
    q = str(payload.get("q") or "").strip()
    if not q:
        raise HTTPException(400, "Type something to search for.")
    for old in SEARCHES.values():
        old["cancel"].set()
    _search_seq[0] += 1
    sid = str(_search_seq[0])
    job = {"id": sid, "q": q, "cat": payload.get("cat") or "all", "sites": [], "done": False, "result": None,
           "error": None, "seconds": None, "t0": time.monotonic(), "cancel": threading.Event()}
    for k in [k for k, v in SEARCHES.items() if v["done"]][:-3]:       # keep a few finished ones
        SEARCHES.pop(k, None)
    SEARCHES[sid] = job
    job["task"] = asyncio.create_task(_run_search(job, config.load()))
    return {"id": sid}


@app.get("/api/search/progress")
def search_progress(id: str):
    job = SEARCHES.get(id)
    if not job:
        raise HTTPException(404, "That search is gone (a newer one replaced it).")
    out = {"id": id, "q": job["q"], "done": job["done"], "cancelled": job["cancel"].is_set(),
           "seconds": job["seconds"] if job["done"] else round(time.monotonic() - job["t0"], 1),
           "sites": [{k: s.get(k) for k in ("name", "status", "count", "seconds")} for s in job["sites"]]}
    if job["done"]:
        if job["error"]:
            out["error"] = job["error"]
        elif job["result"] is not None:
            out["result"] = job["result"]
    return out


# ---------------- qBittorrent search plugins ----------------
@app.get("/api/qbit/plugins")
def qbit_plugins():
    qb = _qb()
    try:
        return {"plugins": qb.search_plugins()}
    except QBitError as e:
        raise HTTPException(502, f"qBittorrent's search isn't available: {e}")
    finally:
        qb.close()


@app.post("/api/qbit/plugins/{action}")
def qbit_plugin_action(action: str, payload: dict = Body(default={})):
    """install {url} / uninstall {name} / enable {name, on} / update."""
    qb = _qb()
    try:
        if action == "install":
            url = _text(payload, "url")
            if not re.match(r"^https?://\S+\.py$", url, re.I):
                raise HTTPException(400, "Paste the plugin's web address: it ends in .py (a qBittorrent search plugin).")
            qb.plugin_install(url)
        elif action == "uninstall":
            qb.plugin_uninstall(_text(payload, "name", "Plugin name"))
        elif action == "enable":
            qb.plugin_enable(_text(payload, "name", "Plugin name"), bool(payload.get("on")))
        elif action == "update":
            qbitsearch.update_plugins(config.load(), qb)
        elif action == "install-scanarr":     # (re)install Scanarr's own plugins: Knaben, The Pirate Bay, YTS
            qbitsearch.install_plugins(config.load(), qb, list(qbitsearch.CATALOGUE))
        else:
            raise HTTPException(400, "unknown action")
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    indexers.clear_plugin_cache()
    return {"ok": True}


def _mark_library(results, cfg):
    """Give each movie/TV result its clean name ("group": same title and year/episode = one group) and
    "in_library" when you already have it. SSD database only - never reads the HDD."""
    try:
        cfg = folders.attach(dict(cfg))
    except Exception:
        cfg = None
    for r in results:
        kind = r.get("kind")
        if kind not in config.VIDEO_KINDS:
            continue
        try:
            if cfg:
                name, target = _target_for(r.get("title") or "", kind, cfg)
                r["in_library"] = bool(activity.library_find(target, root=config.kind_dir(cfg, kind)))
            else:
                name, _ = _target_for(r.get("title") or "", kind, {**config.load(), "folders": {"completed": "", "temp": ""}})
            r["group"] = f"{kind}:{name.lower()}"
        except Exception:
            pass


@app.get("/api/indexer-health")
async def indexer_health():
    import time as _t
    idx, errors = await indexers.all_indexers(config.load())
    out = []
    for i in idx:
        n = i["name"]
        h = indexers.HEALTH.get(n, {})
        tot = h.get("ok", 0) + h.get("fail", 0)
        status = ("skipped" if indexers.skipped(n) else "failing" if h.get("streak") else
                  "slow" if (h.get("last_ms") or 0) > 500 * float(config.load().get("indexer_timeout") or 40) else "ok" if tot else "unknown")
        out.append({"name": n, "status": status, "last_ms": h.get("last_ms"), "success": round(100 * h.get("ok", 0) / tot) if tot else None,
                    "searches": tot, "last_error": h.get("last_error"), "test": indexers.TESTS.get(n),
                    "skip_mins": max(0, int((h.get("skip_until", 0) - _t.time()) / 60)) if indexers.skipped(n) else 0})
    return {"indexers": out, "errors": errors, "managed": bool((config.load().get("stack") or {}).get("managed"))}


@app.post("/api/indexers/test")
async def indexers_test(payload: dict = Body(default={})):
    """Test all indexers (Test all button), or the ones named (a search found them slow / not answering;
    a test from the last 10 minutes is reused then)."""
    cfg = config.load()
    idx, errors = await indexers.all_indexers(cfg)
    names = payload.get("names")
    if names:
        idx = [i for i in idx if i["name"] in names]
    if not idx:
        raise HTTPException(400, errors[0]["error"] if errors else "No indexers to test.")
    res = await indexers.test_many(idx, fresh=not names or bool(payload.get("fresh")))
    return {"results": res, "errors": errors}


@app.post("/api/indexer-health/reset")
def indexer_health_reset(payload: dict = Body(default={})):
    indexers.reset_health(payload.get("name"))
    return {"ok": True}


def _target_for(title, kind, cfg):
    i = naming.parse(title, "movie" if kind == "movies" else "episode")
    if kind == "movies":
        return naming.movie_name(i["title"] or title, i["year"]), naming.movie_target(
            config.kind_dir(cfg, "movies"), i["title"] or title, i["year"], ".mkv", cfg.get("movie_folders", True))
    if not i["episodes"]:
        return f"{naming.clean(i['title'] or title)} (season pack, each episode renamed)", \
            os.path.join(config.kind_dir(cfg, "tv"), naming.clean(i["title"] or title))
    return naming.episode_name(i["title"], i["season"] or 1, i["episodes"]), naming.episode_target(
        config.kind_dir(cfg, "tv"), i["title"], i["season"] or 1, i["episodes"], ".mkv")


@app.get("/api/preview")
def preview(title: str, kind: str = "movies"):
    """Clean name a release will get, where it lands, and whether you already have it."""
    cfg = config.load()
    try:
        folders.attach(cfg)
    except folders.FoldersUnavailable:
        cfg = None
    if kind not in config.VIDEO_KINDS:
        tidy = kind in processor.TIDY_KINDS and config.load().get("tidy_names", True)
        return {"name": naming.tidy(title) if tidy else None, "folder": config.kind_dir(cfg, kind) if cfg else None, "exists": None}
    if cfg is None:
        name, _ = _target_for(title, kind, {**config.load(), "folders": {"completed": "", "temp": ""}})
        return {"name": name, "folder": None, "exists": None}
    name, target = _target_for(title, kind, cfg)
    found = activity.library_find(target, root=config.kind_dir(cfg, kind))  # SSD database only - never reads the HDD
    return {"name": name, "folder": os.path.dirname(target),
            "exists": os.path.relpath(found, config.completed_dir(cfg)) if found else None}


def _add_to_qbit(kind, size=0, force=False, url=None, torrent=None):
    """Send a magnet/link (url) or a .torrent file (torrent=(filename, bytes)) to qBittorrent, after checking
    there's room for it. It downloads into Temp/QBit and, once finished, lands in Unsorted (movies/TV)
    or its own folder (other kinds)."""
    cfg = _cfg_with_folders()
    if kind not in config.KINDS:
        raise HTTPException(400, f"kind must be one of {', '.join(config.KINDS)}")
    if not force:
        need = int(size or 0) + float(cfg.get("min_free_gb") or 0) * 1024 ** 3
        fs = free_space(cfg)
        for label, key in (("Temp", "temp"), ("Completed", "completed")):
            free = fs.get(key)
            if free is not None:
                if free < need:
                    raise HTTPException(409, f"Not enough space in {label}: {free / 1024**3:.1f} GB free, "
                                             f"needs {need / 1024**3:.1f} GB (incl. {cfg.get('min_free_gb')} GB reserve)")
    cat = cfg["categories"].get(kind, kind)
    savepath = config.save_dir(cfg, kind)
    qb = _qb()
    try:
        args = (url, cat, _qpath(cfg, savepath), _qpath(cfg, config.temp_dir(cfg, "qbit")) or None)
        qb.add(*args, torrent=torrent) if torrent else qb.add(*args)
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    return {"ok": True, "savepath": savepath}


@app.post("/api/send")
def send(payload: dict = Body(...)):
    return _add_to_qbit(payload.get("kind"), payload.get("size"), payload.get("force"), url=_text(payload, "download", "Download link"))


# ---------------- adding torrents by hand (file, magnet, phone share, magnet handler) ----------------
def _torrent_from(payload):
    """-> (info, url, torrent) from {"magnet": ...} or {"torrent": base64, "filename": ...}."""
    try:
        if _text(payload, "torrent"):
            import base64
            import binascii
            try:
                data = base64.b64decode(payload["torrent"], validate=False)
            except (binascii.Error, ValueError):
                raise addtorrent.BadTorrent("couldn't read the file")
            fn = os.path.basename(payload.get("filename") or "upload.torrent") or "upload.torrent"
            return addtorrent.read_torrent(data), None, (fn, data)
        link = _text(payload, "magnet")
        if not link:
            raise addtorrent.BadTorrent("Paste a magnet link or choose a .torrent file.")
        if link.lower().startswith(("http://", "https://")):
            name = os.path.basename(link.split("?")[0]) or link
            return {"name": name, "size": 0, "files": [], "infohash": None}, link, None
        return addtorrent.read_magnet(link), link, None
    except addtorrent.BadTorrent as e:
        raise HTTPException(400, str(e))


@app.post("/api/add/inspect")
def add_inspect(payload: dict = Body(...)):
    """Name, size, files and guessed type of a torrent before adding it."""
    info, _url, _t = _torrent_from(payload)
    files = info["files"]
    return {"name": info["name"], "size": info["size"], "infohash": info["infohash"],
            "files": len(files), "kind": addtorrent.guess_kind(info["name"], files),
            "top_files": sorted(files, key=lambda f: -f["size"])[:5]}


@app.post("/api/add")
def add_torrent(payload: dict = Body(...)):
    info, url, torrent = _torrent_from(payload)
    kind = payload.get("kind") or addtorrent.guess_kind(info["name"], info["files"])
    r = _add_to_qbit(kind, info["size"], payload.get("force"), url=url, torrent=torrent)
    activity.log(info["name"], "added", r["savepath"], "added by hand" + (" (.torrent file)" if torrent else ""))
    return {**r, "name": info["name"], "kind": kind}


@app.get("/share")
def share_target(title: str = "", text: str = "", url: str = ""):
    """Android Share menu -> installed Scanarr web app. Opens the Add dialog with the shared link."""
    from urllib.parse import quote
    link = addtorrent.find_link(url, text, title)
    return RedirectResponse(f"/?add={quote(link, safe='')}" if link else "/?add=none", status_code=303)


# ---------------- peek (file list before downloading) ----------------
def _btih(download, infohash):
    import base64
    import re as _re
    h = (infohash or "").lower()
    if len(h) == 40:
        return h
    m = _re.search(r"urn:btih:([a-zA-Z0-9]+)", download or "")
    if m:
        v = m.group(1)
        if len(v) == 40:
            return v.lower()
        if len(v) == 32:
            try:
                return base64.b32decode(v.upper()).hex()
            except ValueError:
                return None
    return None


@app.post("/api/peek")
def peek_start(payload: dict = Body(...)):
    cfg = _cfg_with_folders()
    kind = payload.get("kind") if payload.get("kind") in config.KINDS else "other"
    h = _btih(payload.get("download"), payload.get("infohash"))
    if not h:
        raise HTTPException(400, "This result has no info hash, so it can't be peeked.")
    qb = _qb()
    try:
        existing = qb.info(h)
        if existing and processor.PEEK_TAG not in (existing.get("tags") or ""):
            raise HTTPException(409, "Already in qBittorrent.")
        if not existing:
            savepath = config.save_dir(cfg, kind)
            qb.add(payload["download"], cfg["categories"].get(kind, kind), _qpath(cfg, savepath),
                   _qpath(cfg, config.temp_dir(cfg, "qbit")) or None, metadata_only=True, tags=processor.PEEK_TAG)
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    return {"hash": h}


@app.get("/api/peek/{h}")
def peek_get(h: str, kind: str = "other"):
    qb = _qb()
    try:
        t = qb.info(h)
        if not t:
            raise HTTPException(404, "Torrent is gone (blocked or removed).")
        files = qb.files(h)
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    if not files:
        return {"pending": True, "state": t.get("state"), "peers": t.get("num_seeds", 0)}
    items, warns = processor.peek_info(files, kind)
    return {"pending": False, "files": items, "warnings": warns, "name": t.get("name")}


@app.post("/api/peek/{h}/start")
def peek_go(h: str, payload: dict = Body(...)):
    cfg = _cfg_with_folders()
    kind = payload.get("kind") if payload.get("kind") in config.KINDS else "other"
    skip = _ints(payload, "skip")
    qb = _qb()
    try:
        t = qb.info(h)
        if not t:
            raise HTTPException(404, "Torrent is gone.")
        n_files = len(qb.files(h))
        if n_files and len(skip) >= n_files:
            raise HTTPException(400, "Select at least one file.")
        qb.file_prio(h, skip, 0)
        cat = cfg["categories"].get(kind, kind)
        if t.get("category") != cat:
            qb.set_category(h, cat)
            qb.set_location(h, _qpath(cfg, config.save_dir(cfg, kind)))
        qb.remove_tag(h, processor.PEEK_TAG)
        qb.control("start", [h])
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    return {"ok": True}


@app.post("/api/peek/{h}/cancel")
def peek_cancel(h: str):
    qb = _qb()
    try:
        t = qb.info(h)
        if t and processor.PEEK_TAG in (t.get("tags") or ""):
            qb.delete(h, delete_files=True)
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    return {"ok": True}


# ---------------- downloads (qBittorrent) ----------------
def finished_downloads(cfg, live_names, days=30, limit=300):
    """Downloads Scanarr finished and removed from qBittorrent (no seeding), from its own history -
    so they still show (and count) under Downloads -> Completed. Nothing here touches the disk."""
    try:
        folders.attach(cfg)
        dirs = sorted(((k, config.kind_dir(cfg, k)) for k in config.KINDS), key=lambda x: -len(x[1]))
    except Exception:
        dirs = []
    labels = {v.lower(): k for k, v in [("movies", "Movies"), ("tv", "TV"), ("audio", "Audio"), ("books", "Books"),
                                        ("software", "Software"), ("games", "Games"), ("xxx", "Extras"), ("other", "Other")]}
    labels["xxx"] = "xxx"   # history written before 1.2.0
    sizes = {}                                  # sizes from the folder index (no disk access)
    for f in ((activity.kv_json("folder_index") or {}).get("folders") or {}).values():
        for it in f.get("items") or []:
            sizes[os.path.normcase(os.path.join(f.get("path") or "", it["name"]))] = it.get("size")
    cutoff = time.time() - days * 86400
    out, seen = [], set()
    for r in activity.recent(3000):
        if r["ts"] < cutoff:
            break
        if r["status"] not in ("renamed", "completed") or r["torrent"] in seen or r["torrent"] in live_names:
            continue
        seen.add(r["torrent"])
        target = r.get("target") or ""
        kind = next((k for k, d in dirs if d and (target + os.sep).startswith(d.rstrip("\\/") + os.sep)), None)
        kind = kind or labels.get((r.get("message") or "").lower()) or "other"
        out.append({"hash": f"done-{r['id']}", "name": r["torrent"], "kind": kind, "size": sizes.get(os.path.normcase(target)) if target else None, "progress": 1,
                    "state": "finished", "added_on": int(r["ts"]), "target": target, "finished": True,
                    "renamed": r["status"] == "renamed"})
        if len(out) >= limit:
            break
    return out


@app.post("/api/folders/refresh")
def folders_refresh():
    """Count Collection's folders again now (reads the disk - you asked for it)."""
    cfg = config.load()
    try:
        folders.attach(cfg)
        processor.folder_index(cfg)
    except QBitError as e:
        raise HTTPException(502, f"qBittorrent: {e}")
    except OSError as e:
        raise HTTPException(500, f"couldn't read Collection: {e}")
    return folders_view()


@app.get("/api/folders")
def folders_view(kind: str = ""):
    """Completed's category folders with counts (from the index - no disk access). ?kind= adds that folder's items."""
    fi = activity.kv_json("folder_index") or {}
    res = []
    for k in config.KINDS:
        f = (fi.get("folders") or {}).get(k)
        if not f or f.get("items") is None:
            continue
        e = {"kind": k, "name": f["name"], "path": f["path"], "count": len(f["items"])}
        if k == kind:
            e["items"] = sorted(f["items"], key=lambda x: -x.get("mtime", 0))
        res.append(e)
    return {"ts": fi.get("ts"), "folders": res}


@app.get("/api/browse")
def browse(path: str = ""):
    """List one folder inside Completed (reads the disk, so it can wake the HDD - only on request)."""
    cfg = _cfg_with_folders()
    root = os.path.realpath(config.completed_dir(cfg))
    full = os.path.realpath(os.path.join(root, path.replace("\\", "/").lstrip("/")))
    if full != root and not full.startswith(root + os.sep):
        raise HTTPException(400, "outside Completed")
    if not os.path.isdir(full):
        raise HTTPException(404, "folder not found")
    items = []
    try:
        with os.scandir(full) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    st = e.stat()
                    d = e.is_dir()
                except OSError:
                    continue
                items.append({"name": e.name, "dir": d, "size": 0 if d else st.st_size, "mtime": int(st.st_mtime)})
    except OSError as e:
        raise HTTPException(500, str(e))
    items.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    rel = os.path.relpath(full, root)
    rel = "" if rel == "." else rel.replace(os.sep, "/")
    return {"path": rel, "full": full, "host": _host_path(cfg, rel), "items": items}


def _host_path(cfg, rel):
    """The same folder as your computer sees it (Settings > Library > Path on your computer)."""
    hp = (cfg.get("host_path") or "").strip()
    if not hp:
        return os.path.join(config.completed_dir(cfg), rel) if rel else config.completed_dir(cfg)
    sep = "\\" if ("\\" in hp or re.match(r"^[A-Za-z]:", hp)) else "/"
    return hp.rstrip("\\/") + (sep + rel.replace("/", sep) if rel else "")


@app.get("/api/downloads")
def downloads():
    cfg = config.load()
    rev = config.categories_rev(cfg)
    qb = _qb()
    try:
        ts, tr = qb.list(), qb.transfer()
    except Exception as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    keep = ("hash", "name", "size", "progress", "dlspeed", "upspeed", "num_seeds", "num_leechs",
            "eta", "state", "ratio", "added_on", "category", "tags", "save_path")
    live = [{**{k: t.get(k) for k in keep}, "kind": rev.get(t.get("category"), "other")}
            for t in ts if processor.PEEK_TAG not in (t.get("tags") or "")]
    return {
        "torrents": live + finished_downloads(cfg, {t["name"] for t in live}),
        "dl_speed": tr.get("dl_info_speed", 0), "up_speed": tr.get("up_info_speed", 0),
        "connection": tr.get("connection_status"),
    }


@app.post("/api/downloads/{action}")
def control(action: str, payload: dict = Body(...)):
    hashes = payload.get("hashes")
    # real info hashes only: qBittorrent takes "all" to mean every torrent
    hashes = [h for h in hashes if isinstance(h, str) and re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", h)] if isinstance(hashes, list) else []
    if not hashes:
        raise HTTPException(400, "no torrents selected")
    qb = _qb()
    try:
        if action == "delete":
            qb.delete("|".join(hashes), delete_files=bool(payload.get("delete_files")))
        elif action in ("stop", "start", "recheck", "reannounce"):
            qb.control(action, hashes)
        else:
            raise HTTPException(400, "unknown action")
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    return {"ok": True}


# ---------------- watchlist ----------------
@app.get("/api/watch")
def watch_list():
    return activity.watches()


@app.post("/api/watch")
def watch_create(payload: dict = Body(...)):
    q = _text(payload, "query")
    if not q:
        raise HTTPException(400, "Search for something first.")
    wid = activity.watch_add(q, payload.get("cat") or "all", payload.get("filters") or {}, payload.get("seen") or [])
    return {"ok": True, "id": wid}


@app.post("/api/watch/{wid}/check")
async def watch_check(wid: int):
    w = activity.watch_get(wid)
    if not w:
        raise HTTPException(404, "not found")
    return {"new": await watch.check(w, config.load())}


@app.post("/api/watch/{wid}/clear")
def watch_clear(wid: int):
    activity.watch_update(wid, hits=[], checked=False)
    return {"ok": True}


@app.post("/api/watch/{wid}/delete")
def watch_remove(wid: int):
    activity.watch_delete(wid)
    return {"ok": True}


@app.post("/api/test/notify")
def test_notify():
    if not watch.notify(config.load(), "Scanarr test", "Notifications are working.", tags="white_check_mark"):
        raise HTTPException(400, "Set an ntfy URL first (or it couldn't be reached).")
    return {"ok": True}


# ---------------- review / renamed / activity ----------------
@app.get("/api/reviews")
def get_reviews():
    cfg = config.load()
    try:
        folders.attach(cfg)
        root = config.completed_dir(cfg)
    except folders.FoldersUnavailable:
        root = None
    out = []
    for r in activity.reviews():
        for it in r["items"]:
            it["dst_rel"] = os.path.relpath(it["dst"], root) if root and it.get("dst") else ""
            it["src_name"] = os.path.basename(it["src"])
        out.append(r)
    return out


@app.post("/api/reviews/{rid}/approve")
def approve(rid: int, payload: dict = Body(...)):
    try:
        processor.approve_review(rid, payload.get("targets", []), config.load())
    except processor.NeedsReview as e:
        raise HTTPException(409, e.args[0])
    except (ValueError, folders.FoldersUnavailable) as e:
        raise HTTPException(400, str(e))
    threading.Thread(target=processor.refresh_index, daemon=True).start()     # Files shows the new name
    return {"ok": True}


@app.post("/api/reviews/{rid}/dismiss")
def dismiss(rid: int):
    activity.set_review_status(rid, "dismissed")
    return {"ok": True}


# ---------------- Library: Unsorted (waiting for your OK) and the Collection
def _lib_call(fn, *a):
    try:
        return fn(*a)
    except folders.FoldersUnavailable as e:
        raise HTTPException(502, str(e))
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/library/unsorted")
def library_unsorted():
    cfg = config.load()
    torrents = None
    try:
        qb = _qb()
        try:
            torrents = qb.list()
        finally:
            qb.close()
    except Exception:
        pass
    return library.unsorted_view(cfg, torrents)


@app.post("/api/library/items/{rid}/plan")
def library_plan(rid: int, payload: dict = Body(...)):
    r = _lib_call(library.replan, rid, payload, config.load())
    return {"ok": True, "reason": r.get("reason") or "", "kind": r["kind"]}


@app.post("/api/library/fixes/{index}/edit")
def library_fix_edit(index: int):
    r = _lib_call(library.edit_fix, index, config.load())
    wake()
    return {"ok": True, "result": r}


@app.post("/api/library/items/{rid}/names")
def library_names(rid: int, payload: dict = Body(...)):
    _lib_call(library.set_names, rid, payload.get("names") or [], config.load())
    return {"ok": True}


@app.get("/api/library/items/{rid}/matches")
def library_matches(rid: int, q: str = ""):
    try:
        return library.candidates(rid, config.load(), q or None)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except httpx.HTTPError as e:
        raise HTTPException(502, f"TMDb: {e}")


@app.post("/api/library/organize")
def library_organize(payload: dict = Body(...)):
    ids, fixes = _ints(payload, "ids"), _ints(payload, "fixes")
    if not ids and not fixes:
        raise HTTPException(400, "Nothing ticked.")
    job = _lib_call(library.organize, ids, fixes, config.load())
    return dict(job)


@app.get("/api/library/organize")
def library_organize_status():
    return dict(library.JOB)


@app.post("/api/library/check")
def library_check():
    """Find fixes: look for better names, language folders and NSFW files in Movies/TV."""
    from . import reorganize
    try:
        if not reorganize.start("preview", config.load()):
            raise HTTPException(409, "Already checking or organizing - try again in a moment.")
    except folders.FoldersUnavailable as e:
        raise HTTPException(502, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/library/fs/{action}")
def library_fs(action: str, payload: dict = Body(...)):
    cfg = config.load()
    paths = payload.get("paths") or []
    if action == "mkdir":
        r = _lib_call(library.mkdir, cfg, payload.get("path", ""), payload.get("name", ""))
    elif action == "rename":
        r = _lib_call(library.rename, cfg, payload.get("path", ""), payload.get("name", ""))
    elif action == "move":
        r = _lib_call(library.move, cfg, paths, payload.get("dest", ""))
    elif action == "recycle":
        r = _lib_call(library.recycle, cfg, paths)
    elif action == "sendback":
        r = _lib_call(library.send_back, cfg, paths, payload.get("kind") or None)
        wake()
    else:
        raise HTTPException(404, "unknown action")
    threading.Thread(target=processor.refresh_index, daemon=True).start()
    return {"ok": True, "result": r}


@app.get("/api/memory")
def memory_info():
    """Where Scanarr's memory file is and how big (Settings > System)."""
    return memory.info()


@app.get("/api/memory/download")
def memory_download():
    p = memory.path()
    if not os.path.exists(p):
        raise HTTPException(404, "Nothing learned yet.")
    return FileResponse(p, media_type="application/json", filename=memory.FILE_NAME)


@app.get("/api/renames")
def get_renames():
    return activity.renames()


@app.get("/api/renames.csv")
def renames_csv():
    """Every rename Scanarr remembers: original name and path next to the new one (a record to keep)."""
    import csv as _csv
    import io as _io
    import time as _t
    buf = _io.StringIO()
    w = _csv.writer(buf)

    def cell(v):      # torrent names come from strangers: "=..." must not run as a formula in Excel
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    w.writerow(["When", "Download", "Original name", "Original path", "New name", "New path", "Undone"])
    for r in activity.renames(1000000):
        w.writerow([_t.strftime("%Y-%m-%d %H:%M", _t.localtime(r["ts"])), *map(cell, (r["label"] or "", os.path.basename(r["src"]), r["src"],
                    os.path.basename(r["dst"]), r["dst"])), "yes" if r["undone"] else ""])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="scanarr-renamed-{_t.strftime("%Y%m%d")}.csv"'})


@app.post("/api/renames/{rid}/undo")
def undo(rid: int):
    try:
        review = processor.undo(rid)
    except (ValueError, OSError) as e:
        raise HTTPException(409, str(e))
    threading.Thread(target=processor.refresh_index, daemon=True).start()
    return {"ok": True, "review": bool(review)}


@app.get("/api/renames/{rid}/subs")
def sub_options(rid: int, lang: str = "en"):
    osub, _ = processor.make_clients(config.load())
    try:
        if not osub.enabled:
            raise HTTPException(400, "Add your OpenSubtitles API key in Settings first.")
        return processor.subtitle_options(rid, lang, osub)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"OpenSubtitles: {e}"[:200])
    finally:
        osub.close()


@app.post("/api/renames/{rid}/subs")
def sub_replace(rid: int, payload: dict = Body(...)):
    osub, _ = processor.make_clients(config.load())
    try:
        dest = processor.subtitle_replace(rid, payload.get("lang", "en"), payload["file_id"], osub)
        return {"ok": True, "path": dest}
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"OpenSubtitles: {e}"[:200])
    finally:
        osub.close()


@app.get("/api/setup-status")
def setup_status():
    """For the setup wizard's final check (and the Apps panel): has the first-start wiring finished?"""
    from . import bootstrap
    st = config.load().get("stack") or {}
    return {"managed": bool(st.get("managed")), "done": bool(st.get("bootstrap_done")), "report": bootstrap.report()}


@app.get("/api/apps")
async def apps(request: Request, refresh: bool = False):
    """Apps panel: qBittorrent (opened through Scanarr), versions, setup report, updates."""
    from . import bootstrap, fswatch, updates
    from .version import REPO, __version__
    cfg = config.load()
    st = cfg.get("stack") or {}
    tg = proxy.targets(cfg) if st.get("managed") else {}

    def qbit_part():
        qb = _qb()
        try:
            v, tr = qb.version(), qb.transfer()
            return {"ok": True, "version": v, "connection": tr.get("connection_status"), "dht": tr.get("dht_nodes")}
        except Exception as e:
            return {"ok": False, "msg": str(e)[:120]}
        finally:
            qb.close()

    q = await asyncio.to_thread(qbit_part)
    out = {
        "scanarr": {"version": __version__, "repo": REPO, "managed": bool(st.get("managed"))},
        "qbit": {**q, "open": "/qbit/" if "qbit" in tg else None, "torrent_port": st.get("torrent_port")},
        "setup": {"done": bool(st.get("bootstrap_done")), "report": bootstrap.report()} if st.get("managed") else None,
        "update": await asyncio.to_thread(updates.info, refresh),
        "library": activity.kv_json("library_stats") or {},
        "events": {"active": fswatch.STATE["active"], "reason": fswatch.STATE["reason"]},
    }
    return out


@app.post("/api/update")
def update_start(body: dict = Body(...)):
    from . import updates
    v = str(body.get("version") or "").lstrip("v")
    try:
        return updates.start(v)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    except httpx.HTTPError as e:
        raise HTTPException(502, f"updater not reachable: {e}")


# ---------------- your folders (Temp / Collection), changed through the updater ----------------
STACK_PATHS = {"save_path": "/data/completed", "temp_path": "/data/temp", "temp_path_enabled": True}


def _agent_call(fn, *a):
    try:
        return fn(*a)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    except httpx.HTTPError as e:
        raise HTTPException(502, f"updater not reachable: {e}")


@app.get("/api/stack/folders")
def stack_folders():
    from . import updates
    return _agent_call(updates.folders)


@app.post("/api/stack/folders/check")
def stack_folder_check(body: dict = Body(...)):
    from . import updates
    return _agent_call(updates.folder_check, str(body.get("path") or ""), body.get("role") or "completed")


@app.post("/api/stack/folders")
def stack_folders_change(body: dict = Body(...)):
    from . import updates
    temp, completed = (str(body.get(k) or "").strip() or None for k in ("temp", "completed"))
    if not (temp or completed):
        raise HTTPException(400, "Choose a new Temp or Collection folder first.")
    if temp and not body.get("force"):
        qb = _qb()
        try:
            busy = [t["name"] for t in qb.list() if t.get("progress", 0) < 1 and processor.PEEK_TAG not in (t.get("tags") or "")]
        except QBitError as e:
            raise HTTPException(502, str(e))
        finally:
            qb.close()
        if busy:
            raise HTTPException(409, f"{len(busy)} download(s) still in Temp (e.g. {busy[0]}). Let them finish first: their "
                                     "unfinished data stays in the old Temp folder and they would start again from zero.")
    return _agent_call(updates.folders_change, temp, completed)


# ---------------- YouTube (and other sites yt-dlp knows) ----------------
@app.get("/api/youtube/status")
def yt_status():
    return youtube.status()


@app.get("/api/youtube/jobs")
def yt_jobs():
    return {"jobs": activity.yt_list(300), **youtube.status()}


@app.get("/api/youtube/search")
def yt_search(q: str, n: int = 20):
    q = q.strip()
    if not q:
        raise HTTPException(400, "Type something to search for.")
    try:
        if youtube.is_link(q):
            p = youtube.probe(q)
            return {"link": True, **p}
        return {"link": False, "results": youtube.search(q, n)}
    except Exception as e:
        raise HTTPException(502, str(e)[:300])


@app.post("/api/youtube/add")
def yt_add(payload: dict = Body(...)):
    items = payload.get("items") or ([payload] if payload.get("url") else [])
    if not isinstance(items, list) or not all(isinstance(x, dict) and isinstance(x.get("url"), str) for x in items):
        raise HTTPException(400, "Nothing to download: no valid link.")
    ids = youtube.add(items)
    if not ids:
        raise HTTPException(400, "Nothing to download: no valid link.")
    return {"ok": True, "ids": ids}


@app.post("/api/youtube/csv")
def yt_csv(payload: dict = Body(...)):
    rows = youtube.parse_csv(_text(payload, "text"), payload.get("mode") or "movie")
    if not rows:
        raise HTTPException(400, "No rows found. The first row should have column names like Title, Year, Language, YouTube link.")
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"rows": rows, "counts": counts}


@app.post("/api/youtube/jobs/{jid}/{action}")
def yt_job(jid: int, action: str):
    if action == "cancel":
        ok = youtube.cancel(jid)
    elif action == "retry":
        ok = youtube.retry(jid)
    elif action == "remove":
        activity.yt_remove(jid)
        ok = True
    else:
        raise HTTPException(400, "unknown action")
    if not ok:
        raise HTTPException(409, "Can't do that to this download right now.")
    return {"ok": True}


@app.post("/api/youtube/update")
def yt_update():
    v = youtube.update(force=True)
    if not v:
        raise HTTPException(502, "Couldn't update yt-dlp right now (no internet, or PyPI unreachable). Scanarr keeps the current version.")
    return {"ok": True, "version": v}


@app.post("/api/youtube/cookies")
def yt_cookies(payload: dict = Body(...)):
    """Your YouTube cookies (cookies.txt, Netscape format) for when YouTube asks for a sign-in."""
    text = payload.get("text") if isinstance(payload.get("text"), str) else ""
    if payload.get("remove"):
        try:
            os.remove(youtube.cookies_file())
        except OSError:
            pass
        return {"ok": True, "cookies": False}
    if "youtube.com" not in text or "\t" not in text:
        raise HTTPException(400, "That doesn't look like a cookies.txt file for youtube.com (Netscape format).")
    with open(youtube.cookies_file(), "w", encoding="utf-8") as f:
        config.private(youtube.cookies_file())       # before anything is in it
        f.write(text)
    return {"ok": True, "cookies": True}


@app.get("/api/youtube/cookies")
def yt_cookies_get():
    return {"cookies": os.path.isfile(youtube.cookies_file())}


@app.post("/api/history/clear")
def history_clear():
    """Clear log: the Log, the finished list in Downloads and the Renamed history."""
    return {"ok": True, "removed": activity.clear_history()}


@app.post("/api/qbit/paths")
def qbit_paths():
    """Point qBittorrent back at the stack's folders (/data/completed and /data/temp inside the containers)."""
    if not (config.load().get("stack") or {}).get("managed"):
        raise HTTPException(400, "Only for setups made by the Scanarr setup wizard.")
    qb = _qb()
    try:
        qb.set_preferences(STACK_PATHS)
    except QBitError as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()
    folders.clear()
    _health_cache["ts"] = 0
    return {"ok": True}


@app.get("/api/update/status")
def update_status():
    from . import updates
    try:
        return updates.status()
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    except httpx.HTTPError:
        return {"job": {"running": True, "steps": [{"name": "Restarting", "status": "run", "detail": "Scanarr is being replaced…"}]}}


@app.get("/api/activity")
def get_activity():
    return activity.recent()


@app.post("/api/process")
def process_now():
    try:
        library.refresh_stale(_cfg_with_folders())
    except Exception as e:
        log.warning("refresh: %s", e)
    wake(manual=True)
    return {"ok": True}


# ---------------- re-organize library (preview, then apply) ----------------
@app.get("/api/reorganize")
def reorganize_status():
    from . import reorganize
    return reorganize.status()


@app.post("/api/reorganize/{phase}")
def reorganize_start(phase: str, payload: dict = Body(default={})):
    from . import reorganize
    if phase not in ("preview", "apply"):
        raise HTTPException(404, "unknown step")
    try:
        if phase == "apply":
            folderguard.guard()
        if not reorganize.start(phase, config.load(), payload.get("selected") if phase == "apply" else None):
            raise HTTPException(409, "Re-organize is already running.")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ---------------- health (status bar) ----------------
_health_cache = {"ts": 0, "val": None}
_disk_cache = {"ts": 0, "key": None, "val": None}  # free-space checks every 10 min, not every poll


def _progress():
    p = dict(processor.PROGRESS)
    u = activity.kv_json("unsorted_progress") or {}
    if not p and u.get("left"):
        p = {"job": "Sorting Unsorted", "waiting": True, "left": u["left"]}
    lib = activity.kv_json("library_stats") or {}
    from . import fswatch
    return {**p, "library_files": lib.get("files"), "library_ts": lib.get("ts"),
            "events": {"active": fswatch.STATE["active"], "reason": fswatch.STATE["reason"]}}


@app.get("/api/progress")
def progress():
    return _progress()


@app.get("/api/health")
async def health():
    if time.time() - _health_cache["ts"] < 20 and _health_cache["val"]:
        return _health_cache["val"]
    cfg = config.load()
    out = {"worker": _status, "progress": _progress(), "reviews": len(activity.reviews()), "subs_pending": activity.pending_subs_count(),
           "watch_hits": sum(len(w["hits"]) for w in activity.watches())}
    # torrent search: qBittorrent's search plugins
    try:
        found, errs = await indexers.all_indexers(cfg)
        found = [i for i in found if i.get("source") == "qbit"]
        if errs and not found:
            raise RuntimeError(errs[0]["error"])
        out["torrent"] = {"ok": bool(found), "label": "Torrent sites",
                          "msg": f"{len(found)} sites" if found else "no search plugins yet",
                          "count": len(found), "names": [i["name"] for i in found],
                          "failing": [i["name"] for i in found if (indexers.TESTS.get(i["name"]) or {}).get("ok") is False]}
    except Exception as e:
        out["torrent"] = {"ok": False, "label": "Torrent sites", "msg": str(e)[:120], "count": 0, "names": [], "failing": []}
    out["prowlarr"] = out["torrent"]     # the name apps before 1.9 read

    # qBit + folders + disk
    def qbit_part():
        res = {}
        qb = _qb()
        try:
            tr = qb.transfer()
            res["qbit"] = {"ok": True, "dl": tr.get("dl_info_speed", 0), "up": tr.get("up_info_speed", 0)}
            f = folders.from_qbit(cfg, qb=qb)
            res["folders"] = f
            lost = folders.not_mounted([f.get("completed"), f.get("temp")])
            if lost:
                res["folder_warning"] = (f"qBittorrent saves to {', '.join(lost)}, which is inside the container, not a folder on "
                                         "your disk - files there are lost on the next update. Set qBittorrent's save paths back "
                                         "to /data/completed and /data/temp, or run the setup wizard's Repair.")
            res["disk"] = {k: v for k, v in free_space({"folders": f}, qb).items() if v is not None}
        except Exception as e:
            res.setdefault("qbit", {"ok": False, "msg": str(e)[:120]})
            res.setdefault("folders", None)
        finally:
            qb.close()
        return res
    out.update(await asyncio.to_thread(qbit_part))
    out["folder_lost"] = folderguard.message()
    out["startup_warning"] = " ".join(backups.startup_messages()) or None
    out["min_free_gb"] = cfg.get("min_free_gb")
    from .version import __version__ as _ver
    out["version"] = _ver
    out["watch_hours"] = cfg.get("watch_hours")
    out["schedule"] = {"renaming_now": processor.in_window(cfg), "mode": cfg.get("rename_mode"),
                       "window": cfg.get("rename_window"), "housekeeping": cfg.get("housekeeping_time")}

    # OpenSubtitles quota
    def subs_part():
        osub, _ = processor.make_clients(cfg)
        try:
            if not osub.enabled:
                return {"ok": None, "msg": "no API key"}
            until = subtitles.limit_until(osub.key, osub.user, osub.pw)
            if until:
                return {"ok": False, "remaining": 0, "limited": True, "retry_at": until,
                        "msg": "Daily download limit reached. Waiting subtitles are tried again within the hour."}
            q = osub.quota()
            return {"ok": q is None or q > 0, "remaining": q, "limited": q == 0,
                    "msg": f"{q} downloads left today" if q is not None else "logged out (add username/password)"}
        except Exception as e:
            return {"ok": False, "msg": str(e)[:120]}
        finally:
            osub.close()
    out["subs"] = await asyncio.to_thread(subs_part)
    _health_cache.update(ts=time.time(), val=out)
    return out


# ---------------- settings ----------------
def _mask(cfg):
    cfg = copy.deepcopy(cfg)
    for sect, key in SECRETS:
        d = cfg[sect] if sect else cfg
        if d.get(key):
            d[key] = SECRET_MASK
    cfg["auth"] = {k: v for k, v in cfg["auth"].items() if k not in ("secret", "env_applied")}
    for i in cfg["indexers"]:
        if i.get("apikey"):
            i["apikey"] = SECRET_MASK
    return cfg

@app.get("/api/events")
async def events(request: Request):
    """Live updates for the open app (Server-Sent Events): downloads every 2 s, health when it changes.
    Only changes are sent, so an idle Scanarr sends almost nothing. The page falls back to polling."""
    async def stream():
        last, tick = {}, 0
        yield "retry: 3000\n\n"
        while not await request.is_disconnected():
            out = {}
            try:
                out["downloads"] = await asyncio.to_thread(downloads)
            except HTTPException as e:
                out["downloads"] = {"error": e.detail}
            except Exception as e:   # noqa: BLE001 - keep the stream alive whatever qBit does
                out["downloads"] = {"error": str(e)}
            if tick % 5 == 0:
                try:
                    out["health"] = await health()
                except Exception:    # noqa: BLE001
                    pass
            for name, val in out.items():
                body = json.dumps(val, default=str)
                if last.get(name) != body:
                    last[name] = body
                    yield f"event: {name}\ndata: {body}\n\n"
            if tick % 10 == 9:
                yield ": ping\n\n"      # keeps proxies from closing a quiet connection
            tick += 1
            await asyncio.sleep(2)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})



@app.get("/api/settings")
def get_settings():
    return _mask(config.load())


@app.post("/api/settings")
def put_settings(request: Request, new: dict = Body(...)):
    old = config.load()
    if not config.valid(new):
        raise HTTPException(400, "These settings aren't in the right format. Reload the page and try again.")
    new = config._merge(old, new)      # a page that doesn't send a setting never resets it
    for sect, key in SECRETS:  # keep existing secrets when the UI sends back the mask
        nd, od = (new.setdefault(sect, {}), old[sect]) if sect else (new, old)
        if nd.get(key) == SECRET_MASK or (sect == "auth" and not nd.get(key)):
            nd[key] = od.get(key, "")
    new["auth"]["secret"] = old["auth"]["secret"]
    new["auth"].pop("env_applied", None)
    if "env_applied" in old["auth"]:
        new["auth"]["env_applied"] = old["auth"]["env_applied"]
    nq = new.setdefault("qbit", {})
    if not str(nq.get("url") or "").strip() and old["qbit"].get("url"):
        nq["url"] = old["qbit"]["url"]   # a blank address only ever breaks Scanarr: keep the working one
    if not str(new["auth"].get("username") or "").strip():
        new["auth"]["username"] = old["auth"]["username"]  # never allow a blank username (lock-out)
    new["auth"]["username"] = str(new["auth"]["username"]).strip()
    old_keys = {i.get("url"): i.get("apikey", "") for i in old["indexers"]}
    for i in new.get("indexers", []):
        if i.get("apikey") == SECRET_MASK:
            i["apikey"] = old_keys.get(i.get("url"), "")
    new.pop("folders", None)
    for k, v in list((new.get("subfolders") or {}).items()):   # one folder name each, always inside Completed
        name = str(v or "").strip().strip("/\\")
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            raise HTTPException(400, f"Folder name for {k} must be a single folder name, e.g. Movies")
        new["subfolders"][k] = name
    saved = config.save(new)
    indexers.clear_plugin_cache()
    folders.clear()
    _health_cache["ts"] = 0
    wake()
    resp = JSONResponse(_mask(saved))
    if (saved["auth"]["password"], saved["auth"]["username"]) != (old["auth"]["password"], old["auth"]["username"]):
        auth.ensure(announce=True)  # print the new login to the log
        _set_session(resp, request, config.load()["auth"])
    return resp


# ---------------- backup / restore ----------------
@app.get("/api/backup")
def backup():
    data = backups.make_zip()
    name = time.strftime("scanarr-backup-%Y%m%d-%H%M.zip")
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/backups")
def backups_list():
    cfg = config.load()
    return {"backups": backups.listing(), "keep": cfg.get("backup_keep"), "folder": backups.folder(),
            "startup": backups.startup_messages()}


@app.get("/api/backups/{name}")
def backups_get(name: str):
    try:
        data = backups.read(name)
    except OSError:
        raise HTTPException(404, "No such backup.")
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/folders/confirm")
def folders_confirm():
    """'This is the right folder': adopt the current Collection/Temp again (e.g. after replacing the disk)."""
    try:
        cfg = folders.attach(config.load())
    except folders.FoldersUnavailable as e:
        raise HTTPException(400, str(e))
    folderguard.confirm(cfg)
    processor._fg["lost"] = []
    activity.log("Folder confirmed", "ok", "", "You confirmed Collection and Temp are the right folders.")
    _health_cache["ts"] = 0
    wake()
    return {"ok": True}


@app.post("/api/restore")
async def restore(request: Request):
    import io
    import json as _json
    import zipfile
    data = await request.body()
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        settings = _json.loads(z.read("settings.json"))
        db = z.read("scanarr.db") if "scanarr.db" in z.namelist() else None
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise HTTPException(400, "That isn't a Scanarr backup file.")
    if not config.valid(settings):
        raise HTTPException(400, "The settings in this backup are damaged. Nothing was changed.")
    if db and not backups.blob_ok(db):
        raise HTTPException(400, "The history database in this backup is damaged.")
    old_auth = config.load()["auth"]
    config.save(settings)
    if db:
        activity.restore_from_bytes(db)
    folders.clear()
    indexers.clear_plugin_cache()
    _health_cache["ts"] = 0
    new_auth = auth.ensure(announce=True)
    relogin = (new_auth["username"], new_auth["password"]) != (old_auth["username"], old_auth["password"])
    resp = JSONResponse({"ok": True, "relogin": relogin})
    _set_session(resp, request, new_auth)
    return resp


@app.post("/api/test/qbit")
def test_qbit():
    qb = _qb()
    try:
        v = qb.version()
        folders.clear()
        f = folders.from_qbit(config.load(), qb=qb)
        return {"ok": True, "version": v, "folders": f}
    except folders.FoldersUnavailable as e:
        return {"ok": True, "version": v, "folders": None, "warning": str(e)}
    except Exception as e:
        raise HTTPException(502, str(e))
    finally:
        qb.close()


# ---------------- qBittorrent options (edited from Scanarr, saved in qBittorrent) ----------------
KIB = 1024
QB_DAYS = ["every day", "weekdays", "weekends", "monday", "tuesday", "wednesday", "thursday", "friday",
           "saturday", "sunday"]   # qBittorrent's scheduler_days 0..9


def _qb_options(p, mode):
    return {
        "up_kbps": (p.get("up_limit") or 0) // KIB, "dl_kbps": (p.get("dl_limit") or 0) // KIB,
        "alt_up_kbps": (p.get("alt_up_limit") or 0) // KIB, "alt_dl_kbps": (p.get("alt_dl_limit") or 0) // KIB,
        "alt_now": bool(mode),
        "schedule": bool(p.get("scheduler_enabled")),
        "schedule_from": f"{p.get('schedule_from_hour', 8):02d}:{p.get('schedule_from_min', 0):02d}",
        "schedule_to": f"{p.get('schedule_to_hour', 20):02d}:{p.get('schedule_to_min', 0):02d}",
        "schedule_days": int(p.get("scheduler_days") or 0),
        "port": p.get("listen_port"),
        "queueing": bool(p.get("queueing_enabled")),
        "max_downloads": p.get("max_active_downloads"), "max_uploads": p.get("max_active_uploads"),
        "max_torrents": p.get("max_active_torrents"),
        "ratio_on": bool(p.get("max_ratio_enabled")), "ratio": p.get("max_ratio"),
        "seed_time_on": bool(p.get("max_seeding_time_enabled")), "seed_minutes": p.get("max_seeding_time"),
        "seed_action": int(p.get("max_ratio_act") or 0),
    }


def _hhmm(v, what):
    try:
        h, m = (int(x) for x in str(v).split(":"))
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except ValueError:
        pass
    raise HTTPException(400, f"{what}: use a time like 18:30")


def _num(d, k, lo, hi, what, cast=int):
    try:
        v = cast(d[k])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, f"{what}: enter a number")
    if not lo <= v <= hi:
        raise HTTPException(400, f"{what}: must be between {lo} and {hi}")
    return v


@app.get("/api/qbit/options")
def qbit_options():
    qb = _qb()
    try:
        p, mode = qb.preferences(), qb.speed_limits_mode()
    except Exception as e:
        raise HTTPException(502, str(e)[:200])
    finally:
        qb.close()
    managed = bool((config.load().get("stack") or {}).get("managed"))
    return {**_qb_options(p, mode), "days": QB_DAYS, "port_locked": managed}


@app.post("/api/qbit/options")
def qbit_options_save(d: dict = Body(...)):
    big = 10 ** 7  # KiB/s (~10 GB/s): plenty
    fh, fm = _hhmm(d.get("schedule_from"), "Slower speeds from")
    th, tm = _hhmm(d.get("schedule_to"), "Slower speeds to")
    prefs = {
        "up_limit": _num(d, "up_kbps", 0, big, "Upload limit") * KIB,
        "dl_limit": _num(d, "dl_kbps", 0, big, "Download limit") * KIB,
        "alt_up_limit": _num(d, "alt_up_kbps", 0, big, "Slower upload limit") * KIB,
        "alt_dl_limit": _num(d, "alt_dl_kbps", 0, big, "Slower download limit") * KIB,
        "scheduler_enabled": bool(d.get("schedule")),
        "schedule_from_hour": fh, "schedule_from_min": fm, "schedule_to_hour": th, "schedule_to_min": tm,
        "scheduler_days": _num(d, "schedule_days", 0, len(QB_DAYS) - 1, "Days"),
        "queueing_enabled": bool(d.get("queueing")),
        "max_active_downloads": _num(d, "max_downloads", -1, 1000, "Active downloads"),
        "max_active_uploads": _num(d, "max_uploads", -1, 1000, "Active uploads"),
        "max_active_torrents": _num(d, "max_torrents", -1, 2000, "Active torrents"),
        "max_ratio_enabled": bool(d.get("ratio_on")),
        "max_ratio": _num(d, "ratio", -1, 9998, "Ratio limit", float),   # -1 = not set
        "max_seeding_time_enabled": bool(d.get("seed_time_on")),
        "max_seeding_time": _num(d, "seed_minutes", -1, 525600, "Seeding time"),
        "max_ratio_act": _num(d, "seed_action", 0, 3, "When the limit is reached"),
    }
    managed = bool((config.load().get("stack") or {}).get("managed"))
    if not managed and d.get("port") not in (None, ""):
        prefs["listen_port"] = _num(d, "port", 1024, 65535, "Torrent port")
    qb = _qb()
    try:
        qb.set_preferences(prefs)
        if "alt_now" in d and bool(d["alt_now"]) != bool(qb.speed_limits_mode()):
            qb.toggle_speed_limits_mode()
        p, mode = qb.preferences(), qb.speed_limits_mode()
    except QBitError as e:
        raise HTTPException(502, str(e)[:200])
    finally:
        qb.close()
    return {**_qb_options(p, mode), "days": QB_DAYS, "port_locked": managed}


@app.post("/api/qbit/alt-speed")
def qbit_alt_speed(d: dict = Body(...)):
    """Switch the slower (alternative) speed limits on/off right now."""
    qb = _qb()
    try:
        if bool(d.get("on")) != bool(qb.speed_limits_mode()):
            qb.toggle_speed_limits_mode()
        return {"alt_now": bool(qb.speed_limits_mode())}
    except QBitError as e:
        raise HTTPException(502, str(e)[:200])
    finally:
        qb.close()


@app.post("/api/test/tmdb")
def test_tmdb():
    status, msg = naming.check_tmdb(config.load().get("tmdb_api_key"))
    if status == "error":
        raise HTTPException(400, msg)
    return {"ok": status == "ok", "status": status, "message": msg}


@app.post("/api/test/opensubtitles")
def test_opensubtitles():
    from .subtitles import check_opensubtitles
    o = config.load().get("opensubtitles") or {}
    status, msg = check_opensubtitles(o.get("api_key"), o.get("username"), o.get("password"))
    if status == "error":
        raise HTTPException(400, msg)
    return {"ok": status == "ok", "status": status, "message": msg}


@app.post("/api/test/indexer")
async def test_indexer(payload: dict = Body(...)):
    cfg = config.load()
    idx = next((i for i in cfg["indexers"] if i.get("url") == payload.get("url")), None)
    if not idx:
        raise HTTPException(404, "Save the feed first, then test it.")
    try:
        await indexers.test_indexer(idx)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(502, str(e)[:200])
