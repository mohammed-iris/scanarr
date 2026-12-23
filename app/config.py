"""Settings stored as JSON in CONFIG_DIR (default /config)."""
import copy
import json
import os
import threading

CONFIG_DIR = os.environ.get("CONFIG_DIR", "/config")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")

# Download types. Movies and TV are renamed; everything else keeps its original name.
KINDS = ["movies", "tv", "audio", "books", "software", "games", "xxx", "other"]
VIDEO_KINDS = ("movies", "tv")

DEFAULTS = {
    # Torrent search is qBittorrent's search plugins (see qbitsearch.py). Optional extra Torznab feeds:
    "indexers": [],  # [{"name": "", "url": "", "apikey": "", "enabled": True}]
    # api_key (qBittorrent 5.2+, Options > Web UI > API Key) or username/password
    "qbit": {"url": "http://qbittorrent:8080", "api_key": "", "username": "", "password": ""},
    # qBittorrent category per download type
    "categories": {**{k: k for k in KINDS}, "xxx": "extras"},   # adult downloads use a discreet name everywhere
    # Folders are read from qBittorrent (Options > Downloads):
    #   Default Save Path = Completed, "another path for incomplete torrents" = Temp.
    # Scanarr must see the same paths as qBit (same /data mount in Docker; same drive on Windows).
    # Sub-folders inside "completed"
    "subfolders": {
        "movies": "Movies", "tv": "TV", "audio": "Audio", "books": "Books",
        "software": "Software", "games": "Games", "xxx": "Extras", "other": "Other",
        "incoming": "Incoming",   # before 1.5: where qBit put movie/TV downloads (now they land in Unsorted)
        "unsorted": "Unsorted",   # finished movie/TV downloads land here, and files you drop in by hand
        "youtube": "YouTube",     # YouTube downloads saved as "Video": YouTube/<channel>/
        "music": "Music",         # YouTube downloads saved as "Audio": Music/<artist>/<album>/
    },
    # YouTube (and other sites yt-dlp knows) - gentle defaults so YouTube doesn't block your IP
    "youtube": {
        "quality": "1080",        # best | 2160 | 1080 | 720 | 480
        "container": "mkv",       # mkv | mp4
        "audio_format": "mp3",    # mp3 | m4a | opus
        "subtitles": True,        # YouTube's own subtitles in your subtitle languages (then the usual search)
        "auto_captions": False,   # also YouTube's automatic captions
        "split_chapters": True,   # Audio: one file per chapter (e.g. a songs jukebox)
        "folder_by": "channel",   # Video: YouTube/<channel>/ or YouTube/<playlist>/
        "pause_seconds": 60,      # wait between downloads
        "rate_limit_kbps": 0,     # 0 = no limit
        "retries": 3,             # tries per download before it's marked failed (an hour or more apart)
        "auto_update": True,      # update yt-dlp once a day (YouTube changes often)
    },
    # Unfinished downloads, inside Temp, one folder per source
    "temp_subfolders": {"qbit": "QBit", "youtube": "YouTube"},
    "language_folders": True,  # Movies/<Language>/Title (Year)/ and TV/<Language>/Show/ (original language, from TMDb)
    "write_nfo": True,         # Scanarr's own .nfo next to each movie (and tvshow.nfo per show) for Jellyfin/Kodi
    # If qBit reports paths differently from how Scanarr sees them (rarely needed)
    "path_map": {"from": "", "to": ""},
    "movie_folders": True,  # Movies/Title (Year)/Title (Year).mkv vs flat
    "tidy_names": True,
    "extras_studio_folders": True,  # Extras/<Studio>/Studio - Title (2023) when the name has a studio     # Extras (adult) and Other get readable names (no format tags); other types keep the release name
    "tmdb_api_key": "",
    "opensubtitles": {"api_key": "", "username": "", "password": ""},
    "lookup": {"wikidata": True, "tvmaze": True, "omdb_key": "", "hash": True},   # where names are looked up
    "subtitle_languages": ["en"],
    # Search result preferences: used for junk flags and the "Best pick" badge
    "prefs": {"quality": "1080p", "max_gb_movie": 4, "max_gb_episode": 1.5,
              "hide_cam": True, "hide_suspicious": False},
    "indexer_test_hours": 6,   # test every indexer in the background this often (0 = off)
    "indexer_timeout": 40,     # seconds; an indexer answering after half of this is shown as slow
    "ntfy_url": "",            # optional push notifications, e.g. https://ntfy.sh/your-secret-topic
    "notify_done": True,       # also push "Ready: <name>" when a download is renamed and on disk (never for Extras)
    # Completed as seen from your computer, for "Copy path" in Files, e.g. \\UGREEN-NAS\Media or C:\My Data\Completed
    "host_path": "",
    "search_presets": [],      # saved filter sets: [{"name": "Movies 1080p", "filters": {...}}]
    "watch_hours": 12,         # how often saved searches (watchlist) are re-checked
    "subtitle_retry_days": 7,
    "log_keep_days": 365,      # Log entries older than this are deleted (min 30; 0 = keep forever)
    "renames_keep_days": 0,    # Renamed history (what Undo uses); 0 = keep forever
    "approve_moves": True,     # "Ask me first": every planned move waits in Library > Unsorted until you press Organize
    "auto_remove": True,       # remove finished torrents from qBit (no seeding)
    "min_free_gb": 2,          # refuse downloads that would leave less than this free
    "backup_keep": 7,          # automatic daily backups of settings + history kept in Config/backups (0 = off)
    "disk_guard_gb": 10,       # pause downloads when Temp or Completed has less than this free (0 = off)
    # slower downloads during these hours (qBittorrent's own scheduler; e.g. keep the internet free in the evening)
    "dead_hours": 6,           # no progress for this long = dead
    "dead_action": "flag",     # flag | remove
    "guard": True,
    "process_external": True,  # also rename/clean up torrents added directly in qBittorrent (no category)
    "poll_seconds": 30,        # how often qBit's API is checked (API only, no disk access)
    # HDD-friendly schedule
    "rename_mode": "immediate",      # immediate | window
    "rename_window": {"start": "02:00", "end": "06:00"},
    # Unsorted folder scan, saving late subtitles, library index refresh:
    #   awake = only when the HDD is already spinning (a download just finished) - never wakes it
    #   daily = at housekeeping_time (wakes the HDD once a day)   off = only on "Check now"
    "housekeeping": "awake",
    "housekeeping_time": "04:00",
    # Web UI login. Printed in the logs at every start (docker logs scanarr).
    "auth": {"username": "admin", "password": "", "secret": ""},
}

_lock = threading.Lock()
_cache = {"mtime": None, "data": None}  # settings are read from disk only when the file changes


def _merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _migrate(d):
    """Settings saved by older versions: the adult folder was 'XXX' by default; it's 'Extras' now."""
    sf = d.get("subfolders") or {}
    if sf.get("xxx") == "XXX":
        sf["xxx"] = "Extras"
    if d.get("indexer_timeout") == 15:  # old default cut off slow sites like The Pirate Bay
        d["indexer_timeout"] = 40
    # 1.9: no Prowlarr any more (torrent search is qBittorrent's search plugins)
    d.pop("prowlarr", None)
    d.pop("qbit_search", None)
    (d.get("temp_subfolders") or {}).pop("prowlarr", None)
    d["indexers"] = [i for i in d.get("indexers") or [] if i.get("source") != "prowlarr"]
    return d


def load():
    """Fresh copy of the settings (callers may modify it). Cached until settings.json changes."""
    with _lock:
        try:
            mtime = os.stat(SETTINGS_FILE).st_mtime_ns
        except FileNotFoundError:
            return copy.deepcopy(DEFAULTS)
        if _cache["mtime"] != (SETTINGS_FILE, mtime):
            try:
                with open(SETTINGS_FILE, encoding="utf-8") as f:
                    data = _migrate(_merge(DEFAULTS, json.load(f)))
            except ValueError:  # half-written or hand-edited badly: keep last good copy
                if _cache["data"] is not None:
                    return copy.deepcopy(_cache["data"])
                raise
            _cache.update(mtime=(SETTINGS_FILE, mtime), data=data)
        return copy.deepcopy(_cache["data"])


def private(path):
    """Owner-only: the file holds the login or API keys. Shares that don't support it (SMB, exFAT) are left alone."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def valid(data):
    """A settings file Scanarr can run with: an object whose sections have the expected type."""
    return isinstance(data, dict) and all(
        isinstance(data[k], type(v)) for k, v in DEFAULTS.items() if k in data and isinstance(v, (dict, list)))


def save(data):
    with _lock:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        merged = _merge(DEFAULTS, data)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2)
        private(tmp)
        os.replace(tmp, SETTINGS_FILE)
        _cache.update(mtime=None, data=None)
        return copy.deepcopy(merged)


def completed_dir(cfg):
    """cfg["folders"] is filled in from qBittorrent by folders.attach()."""
    return os.path.normpath(cfg["folders"]["completed"])


LEGACY_CATEGORIES = {"xxx": "xxx"}   # category used before 1.2.0, still recognised for torrents added back then


def categories_rev(cfg):
    """qBittorrent category -> download type (current names, plus the old 'xxx' one)."""
    rev = {v: k for k, v in cfg["categories"].items()}
    for cat, kind in LEGACY_CATEGORIES.items():
        rev.setdefault(cat, kind)
    return rev


def kind_dir(cfg, kind):
    return os.path.join(completed_dir(cfg), cfg["subfolders"].get(kind, kind))


def temp_dir(cfg, source="qbit"):
    """Where unfinished downloads from one source go: Temp/QBit (torrents), Temp/YouTube."""
    t = (cfg.get("folders") or {}).get("temp")
    if not t:
        return None
    names = cfg.get("temp_subfolders") or {}
    return os.path.join(t, names.get(source) or DEFAULTS["temp_subfolders"].get(source) or "QBit")


def save_dir(cfg, kind):
    """Where a finished torrent of this kind lands: movies and TV in Unsorted (Scanarr sorts them from
    there); every other kind straight in its own folder (they keep their names, only tidied)."""
    return kind_dir(cfg, "unsorted" if kind in VIDEO_KINDS else kind)


def map_path(p, pm):
    """Translate a path as qBittorrent sees it into the path Scanarr sees (Settings > Path map).
    Handles Windows paths (C:\\Scanarr\\completed) mapped into a container (/data/completed)."""
    src, dst = (pm or {}).get("from") or "", (pm or {}).get("to") or ""
    if not (p and src):
        return p
    norm = lambda x: x.replace("\\", "/").rstrip("/")
    pn, sn = norm(p), norm(src)
    if pn.lower() == sn.lower() or pn.lower().startswith(sn.lower() + "/"):
        rest = pn[len(sn):].lstrip("/")
        return os.path.join(dst, *rest.split("/")) if rest else dst
    return p


def unmap_path(p, pm):
    """The reverse: a path as Scanarr sees it -> the path qBittorrent understands (used when adding torrents)."""
    src, dst = (pm or {}).get("from") or "", (pm or {}).get("to") or ""
    if not (p and src and dst):
        return p
    pn, dn = p.replace("\\", "/").rstrip("/"), dst.replace("\\", "/").rstrip("/")
    if pn == dn or pn.startswith(dn + "/"):
        rest = pn[len(dn):].lstrip("/")
        sep = "\\" if "\\" in src else "/"
        base = src.rstrip("\\/")
        return base + (sep + rest.replace("/", sep) if rest else "")
    return p
