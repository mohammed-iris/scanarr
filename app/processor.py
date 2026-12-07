"""Background worker.

Flow: qBittorrent downloads into TEMP, moves finished files to COMPLETED, then Scanarr:
  - movies/TV: fetches subtitles for the original file, renames (moves within COMPLETED) to a
    clean name, removes the torrent and leftover junk. Unsure? -> "Needs review", nothing touched.
  - other types: already in their folder; torrent is removed so nothing seeds.
Also: fake-file guard, dead-torrent cleanup, subtitle retries, and an "Unsorted" drop folder.
"""
import json
import logging
import os
import re
import shutil
import threading
import time

from . import activity, config, folderguard, folders, fswatch, matcher, memory, naming
from .qbit import QBit
from . import subtitles
from .subtitles import OpenSubtitles, os_hash

log = logging.getLogger("scanarr.processor")

DONE_TAG, REVIEW_TAG, CHECKED_TAG, DEAD_TAG = "scanarr-done", "scanarr-review", "scanarr-checked", "scanarr-dead"
PEEK_TAG = "scanarr-peek"
ROUTED_TAG = "scanarr-routed"      # a torrent added in qBit itself, already pointed at Temp/QBit + Unsorted
ARCHIVE_EXT = {".rar", ".zip", ".7z", ".r00", ".001", ".tar", ".gz"}
PEEK_MAX_AGE = 1800  # abandoned peeks are removed after 30 min
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".wmv", ".mpg", ".mpeg", ".webm"}
DANGEROUS_EXT = {".exe", ".scr", ".lnk", ".bat", ".cmd", ".com", ".pif", ".msi", ".vbs", ".vbe",
                 ".js", ".jse", ".wsf", ".ps1", ".hta", ".jar", ".apk", ".dll"}
MIN_VIDEO = 50 * 1024 * 1024  # smaller videos are samples/extras
STABLE_SECONDS = 120          # files in Unsorted must be untouched this long
BATCH_ITEMS = 25              # big catch-ups run part by part so new downloads never wait long
BATCH_SECONDS = 120

WORK_LOCK = threading.Lock()  # one file-moving job at a time (the worker cycle, or "Re-organize library")

# what the worker is busy with right now (shown in the status bar)
PROGRESS = {}
_more = {"unsorted": False}


def set_progress(job=None, done=0, total=None, item=""):
    if job is None:
        PROGRESS.clear()
    else:
        PROGRESS.update(job=job, done=done, total=total, item=item,
                        started=PROGRESS.get("started") if PROGRESS.get("job") == job else time.time())
LANG_TOKENS = {
    "en": {"en", "eng", "english"}, "ml": {"ml", "mal", "malayalam"},
    "ta": {"ta", "tam", "tamil"}, "hi": {"hi", "hin", "hindi"},
    "ar": {"ar", "ara", "arabic"}, "fr": {"fr", "fre", "fra", "french"},
    "es": {"es", "spa", "spanish"}, "de": {"de", "ger", "deu", "german"},
}
_last_error = {}
_backoff = {}   # torrent hash -> {"n": failed checks, "until": timestamp}; avoids re-reading the HDD every poll
MAX_NOT_READY = 6


class NeedsReview(Exception):
    pass


def _tokens(s):
    return set(re.split(r"[^a-z]+", s.lower()))


def _tags(t):
    return {x.strip() for x in (t.get("tags") or "").split(",") if x.strip()}


def map_path(p, pm):
    return config.map_path(p, pm)


def _abs(base, rel):
    return os.path.normpath(os.path.join(base, *rel.split("/")))


def _under(path, root):
    path, root = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(root))
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def is_video(name, size=None):
    ok = os.path.splitext(name)[1].lower() in VIDEO_EXT and "sample" not in os.path.basename(name).lower()
    return ok and (size is None or size >= MIN_VIDEO)


def free_bytes(path):
    p = os.path.abspath(path)
    while not os.path.exists(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    return shutil.disk_usage(p).free


# ---------------------------------------------------------------- planning
def _bundled_subs(video_rel, all_files, langs):
    """.srt files shipped inside the torrent that belong to this video."""
    found = {}
    vdir = os.path.dirname(video_rel)
    vstem = os.path.splitext(os.path.basename(video_rel))[0].lower()
    n_videos = sum(1 for f in all_files if is_video(f["name"], f["size"]))
    for f in all_files:
        name = f["name"]
        if not name.lower().endswith(".srt"):
            continue
        sdir, sbase = os.path.dirname(name), os.path.basename(name).lower()
        belongs = sbase.startswith(vstem) or (
            n_videos == 1 and (sdir == vdir or os.path.dirname(sdir) == vdir))
        if not belongs:
            continue
        toks = _tokens(sbase.replace(vstem, " ")) | _tokens(sdir.split("/")[-1] if sdir != vdir else "")
        for lang in langs:
            if lang not in found and toks & LANG_TOKENS.get(lang, {lang}):
                found[lang] = name
    return found


def _lang_of(match, note, label):
    """Language as a folder name: what a note says (you chose it, or your source knows), then the database's
    original language, then the release name."""
    for v in ((note or {}).get("language"), (match or {}).get("language") if isinstance(match, dict) else None):
        name = naming.language_name(v) or (naming.LANGUAGES.get(v) if v else None) or \
            (v if v and naming.is_language_folder(v) else None)
        if name:
            return name.title() if name.islower() else name
    return naming.language_from_release(label)


def _lookup(kind, name, cfg, tmdb, title=None, year=None, lang=None):
    """Ask the databases (TMDb, Wikidata, TVmaze, OMDb) which film or show this is. None when unsure."""
    try:
        return matcher.identify(kind, name, matcher.sources(cfg, tmdb), title=title, year=year, lang=lang)
    except Exception as e:
        log.warning("lookup failed: %s", e)
        return None


def _by_hash(base, f, cfg):
    """The exact film for this file from its OpenSubtitles hash (reads 128 KB). None without a key or a match."""
    osk = (cfg.get("opensubtitles") or {}).get("api_key")
    if not (base and osk and cfg.get("lookup", {}).get("hash", True)):
        return None
    try:
        h = os_hash(os.path.join(base, *f["name"].split("/")))
        o = OpenSubtitles(osk)
        try:
            return o.identify(h)
        finally:
            o.close()
    except Exception as e:
        log.info("hash lookup failed: %s", e)
        return None


def plan_videos(label, rel_files, kind, cfg, tmdb, note=None, keep_show_dir=True, base=None, lang_hint=None):
    """rel_files: [{"name": relative path, "size": bytes}]. Returns list of plan items or raises NeedsReview
    (with the best-guess items attached so the user only has to correct them).
    note: what the source already knows (title, year, language, tmdb_id, source - e.g. a YouTube download or
    your CSV); it wins over the file name, and with a title and year no TMDb match is needed."""
    note = note or {}
    videos = [f for f in rel_files if is_video(f["name"])]
    big = [f for f in videos if f["size"] >= MIN_VIDEO]
    videos = big or videos[:1]
    if not videos:
        raise NeedsReview("no video file found", [])
    hint = "movie" if kind == "movies" else "episode"
    tinfo = naming.parse(label, hint)
    langdirs = cfg.get("language_folders", True)
    items, problems = [], []
    for f in videos:
        ext = os.path.splitext(f["name"])[1].lower()
        finfo = naming.parse(os.path.basename(f["name"]), hint)
        meta = {"release": os.path.splitext(os.path.basename(f["name"]))[0]}
        extra = {}
        if kind == "movies":
            info = tinfo if len(videos) == 1 and tinfo.get("title") else finfo
            title = note.get("title") or info.get("title") or finfo.get("title")
            year = note.get("year") or info.get("year") or finfo.get("year")
            trusted = bool(note.get("title") and note.get("year"))   # you (or your CSV) said what it is
            match = _by_hash(base, f, cfg) if not trusted else None
            if match and match.get("kind") == "movie":
                title, year, trusted = match["title"], match.get("year") or year, True   # the file itself told us
                match = {**match, "id": match.get("tmdb_id")}
                more = _lookup("movie", label, cfg, tmdb, title, year, lang_hint)        # poster, language, plot
                if more and more.get("year") == year:
                    match = {**more, **{k: v for k, v in match.items() if v}}
            elif title and trusted and tmdb.key:
                try:
                    match = tmdb.movie(title, year)
                except Exception as e:
                    log.warning("TMDb lookup failed: %s", e)
                    match = "error"
            elif title or label:
                match = _lookup("movie", label + " " + os.path.basename(f["name"]), cfg, tmdb, title, year,
                                lang_hint or naming.language_from_release(label))
            if isinstance(match, dict) and trusted and match.get("year") and year and abs(int(match["year"]) - int(year)) > 1:
                match = None                                    # TMDb found another film: keep what the note says
            if isinstance(match, dict) and not trusted:
                title, year = match["title"], match.get("year") or year
            if not title:
                problems.append("couldn't read a title")
            elif tmdb.key and match is None and not trusted:
                problems.append(f"no match for '{title}'")
            elif not year:
                problems.append(f"no year for '{title}'")
            lang = _lang_of(match, note, label)
            root = config.kind_dir(cfg, "movies")
            if langdirs and lang:
                root = os.path.join(root, naming.clean(lang))
            target = naming.movie_target(root, title or naming.tidy(label), year, ext, cfg.get("movie_folders", True))
            meta.update(query=title, year=year)
            mm = match if isinstance(match, dict) else {}
            extra["info"] = {"title": title, "year": year, "language": lang, "tmdb_id": mm.get("id") or note.get("tmdb_id"),
                             "poster": mm.get("poster")}
            if cfg.get("write_nfo", True) and title:
                m = match if isinstance(match, dict) else {}
                extra["nfo"] = {"title": title, "year": year, "original_title": m.get("original_title"),
                                "plot": m.get("plot") or note.get("plot"), "tmdb_id": m.get("id") or note.get("tmdb_id"),
                                "tags": [t for t in (lang,) if t], "source": note.get("source"),
                                "release": os.path.basename(f["name"])}
        else:
            show = note.get("title") or finfo.get("title") or tinfo.get("title")
            season = finfo.get("season") or tinfo.get("season") or 1
            eps = finfo.get("episodes") or (tinfo.get("episodes") if len(videos) == 1 else [])
            if not eps:                                      # "Part 1", "Ep 3", "Show - 02 - Title": no SxxExx
                m = EPISODE_NO.search(os.path.splitext(os.path.basename(f["name"]))[0]) or \
                    (EPISODE_NO.search(str(label)) if len(videos) == 1 else None)
                if m:
                    eps = [int(m.group(1) or m.group(2))]
            match = None
            if note.get("title") and tmdb.key:
                try:
                    match = tmdb.show(show, finfo.get("year") or tinfo.get("year"))
                except Exception as e:
                    log.warning("TMDb lookup failed: %s", e)
                    match = "error"
            elif show:
                match = _lookup("tv", label + " " + os.path.basename(f["name"]), cfg, tmdb, show,
                                finfo.get("year") or tinfo.get("year"), lang_hint or naming.language_from_release(label))
                if match and not match.get("id") and tmdb.key:          # episode titles need the TMDb id
                    try:
                        match = tmdb.show(match["title"], match.get("year")) or match
                    except Exception as e:
                        log.warning("TMDb lookup failed: %s", e)
            titles = {}
            if match and match != "error":
                show = match["title"]
                if eps:
                    try:   # episode titles are a nice-to-have: without them the name is just "Show S01E01"
                        titles = tmdb.episode_titles(match.get("id"), season)
                    except Exception as e:
                        log.warning("TMDb episode titles failed: %s", e)
            if not show:
                problems.append("couldn't read a show name")
            elif not eps:
                problems.append(f"no episode number in {os.path.basename(f['name'])}")
            elif tmdb.key and match is None:
                problems.append(f"no match for '{show}'")
            tvroot = config.kind_dir(cfg, "tv")
            lang = _lang_of(match, note, label)
            have = activity.library_show_dir(tvroot, naming.clean(show)) if show and keep_show_dir else None
            if have:                                         # a show you already have stays where it is
                root = os.path.dirname(have)
            else:
                root = os.path.join(tvroot, naming.clean(lang)) if langdirs and lang else tvroot
            target = naming.episode_target(root, show or naming.tidy(label), season, eps or [0], ext, titles)
            meta.update(query=show, season=season, episode=(eps or [None])[0])
            mm = match if isinstance(match, dict) else {}
            extra["info"] = {"title": show, "year": mm.get("year"), "language": lang, "tmdb_id": mm.get("id"),
                             "poster": mm.get("poster"), "season": season}
            if cfg.get("write_nfo", True) and show and isinstance(match, dict):
                extra["tvnfo"] = {"title": show, "year": match.get("year"), "original_title": match.get("original_title"),
                                  "plot": match.get("plot"), "tmdb_id": match.get("id"), "tags": [t for t in (lang,) if t]}
        items.append({"src_rel": f["name"], "dst": target, "meta": meta, **extra})
    if problems:
        raise NeedsReview("; ".join(dict.fromkeys(problems)), items)
    return items


def plan_extras(label, rel_files, cfg):
    """NSFW downloads: readable names, no database, into Extras (or Extras/<Studio>/). Never Movies or TV.
    Only the videos are kept; no subtitles or .nfo are added."""
    root = config.kind_dir(cfg, "xxx")
    vids = [f for f in rel_files if is_video(f["name"], f.get("size"))]
    if not vids:
        raise NeedsReview("no video found", [])
    studio, name = naming.tidy_parts(label)
    if not name:
        studio, name = naming.tidy_parts(os.path.splitext(os.path.basename(vids[0]["name"]))[0])
    if not studio:                       # "MylfLabs.24.11.30..." - a known (or learned) studio as the first word
        key = naming.studio_key(label)
        first = re.split(r"[ ._\-\[\]\(\)]+", str(label).strip(" ._-[("))[0] if label else ""
        if key and (key[7:] in naming.NSFW_STUDIOS or memory.rule(key) or naming._SCENE_DATE.match(str(label))):
            studio = first
    folder = os.path.join(root, naming.clean(studio)) if studio and cfg.get("extras_studio_folders", True) else root
    items, many = [], len(vids) > 1
    for f in sorted(vids, key=lambda f: f["name"]):
        ext = os.path.splitext(f["name"])[1].lower()
        stem = naming.clean(name)
        if many:
            stem += " - " + naming.clean(naming.tidy(os.path.splitext(os.path.basename(f["name"]))[0]) or str(len(items) + 1))
        items.append({"src_rel": f["name"], "dst": os.path.join(folder, stem + ext), "kind": "xxx",
                      "meta": {"query": name}})
    return items


def plan_other(label, rel_files, cfg):
    """Set type Other: keep the files as they are, in Other/<name>/."""
    root = config.kind_dir(cfg, "other")
    folder = os.path.join(root, naming.clean(naming.tidy(label) or label))
    return [{"src_rel": f["name"], "dst": os.path.join(folder, os.path.basename(f["name"])), "kind": "other", "meta": {}}
            for f in rel_files if is_video(f["name"], f.get("size"))]


EPISODE_MARK = re.compile(r"\bS\d{1,2}[ ._-]?E\d{1,3}\b|\b\d{1,2}x\d{2}\b", re.I)
SHOW_HINT = re.compile(r"\b(?:part|pt|episode|ep|chapter)[ ._-]?\d{1,2}\b|\bseason\b|\bcomplete[ ._-]series\b|"
                       r"\bmini[ ._-]?series\b|\bdocu[ ._-]?series\b", re.I)
EPISODE_NO = re.compile(r"\b(?:part|pt|episode|ep|e|chapter)[ ._-]?(\d{1,3})\b|\s-\s(\d{1,3})(?:\s-\s|\.\w+$|$)", re.I)


def movie_or_show(label, rel_files, cfg, tmdb, lang_hint=None):
    """A download typed Movies: is it really a show? Episode numbers in its files say so outright. Otherwise, when
    there's a sign (several videos, 'Part 2', 'Season', 'Complete Series') or no film matches, the databases are
    asked for both a film and a show, and the show wins only when it matches clearly better."""
    vids = [f for f in rel_files if is_video(f["name"], f.get("size"))]
    big = [f for f in vids if f.get("size", MIN_VIDEO) >= MIN_VIDEO] or vids
    names = [os.path.basename(f["name"]) for f in big]
    if any(EPISODE_MARK.search(n) for n in names):
        return "tv"
    sign = len(big) > 1 or bool(SHOW_HINT.search(str(label))) or any(SHOW_HINT.search(n) for n in names)
    film = _lookup("movie", label, cfg, tmdb, lang=lang_hint)
    if film and not sign:
        return "movies"
    show = _lookup("tv", label, cfg, tmdb, lang=lang_hint)
    if show and (film is None or show.get("score", 0) >= film.get("score", 0) + matcher.MARGIN):
        log.info("%s: a show (%s %.2f) rather than a film (%s)", label, show.get("title"), show.get("score", 0),
                 f"{film.get('title')} {film.get('score', 0):.2f}" if film else "none")
        return "tv"
    return "movies"


def plan_any(label, rel_files, kind, cfg, tmdb, note=None, keep_show_dir=True, base=None, lang_hint=None):
    """The plan for one download, whatever its type. NSFW names go to Extras even when the indexer said Movies."""
    user_set = bool((note or {}).get("kind"))
    if not user_set:
        rule = memory.rule(naming.studio_key(label))           # you marked this studio before
        if rule and rule.get("kind") in ("xxx", "other", "movies", "tv"):
            kind = rule["kind"]
        elif kind in ("movies", "tv", "other") and naming.looks_nsfw(label):
            kind = "xxx"
        if kind in ("movies", "tv") and not (note or {}).get("title"):
            m = memory.rule(naming.title_key(label)) or memory.similar(naming.title_key(label))   # you picked it before
            if m and m.get("title"):
                note = {**(note or {}), **{k: m[k] for k in ("title", "year", "language", "tmdb_id") if m.get(k)}}
                kind = m.get("kind") or kind
        if kind == "movies" and not rule and not (note or {}).get("title") and cfg.get("show_check", True):
            kind = movie_or_show(label, rel_files, cfg, tmdb, lang_hint)
    if kind == "xxx":
        return plan_extras(label, rel_files, cfg), "xxx"
    if kind == "other":
        return plan_other(label, rel_files, cfg), "other"
    return plan_videos(label, rel_files, kind, cfg, tmdb, note=note, keep_show_dir=keep_show_dir, base=base,
                       lang_hint=lang_hint), kind


SUB_PART = ".scanarr-sub"


def prefetch_subs(items, cfg, osub, all_files=None, base=""):
    """Ask me first: look for subtitles while the item is Fetching, so Unsorted shows what was found before
    you press Organize. Found ones are kept next to the original file as <name>.<lang>.scanarr-sub and moved
    in place by Organize; missing ones are searched again when you organize (then daily)."""
    langs = cfg.get("subtitle_languages") or []
    for it in items:
        if it.get("kind") in ("xxx", "other") or not langs:
            continue
        found, missing = it.setdefault("subs", {}), []
        bundled = _bundled_subs(it["src_rel"], all_files, langs) if all_files and it.get("src_rel") else {}
        stem = os.path.splitext(it["src"])[0]
        for lang in langs:
            if lang in found and os.path.exists(found[lang].get("path", "")):
                continue
            if lang in bundled:
                found[lang] = {"path": _abs(base, bundled[lang]), "how": "in the download", "temp": False}
                continue
            if not getattr(osub, "enabled", False):
                missing.append(lang)
                continue
            dest = f"{stem}.{lang}{SUB_PART}"
            try:
                got = osub.fetch(lang, it["src"], dest, **_sub_kw(it.get("meta") or {}))
            except subtitles.LimitReached:
                it["subs_limit"] = True                    # Unsorted says so; it's looked for again later
                got = None
            except Exception as e:
                log.warning("subtitle prefetch %s: %s", lang, e)
                got = None
            if got:
                found[lang] = {"path": dest, "how": got, "temp": True}
            else:
                missing.append(lang)
        it["subs_missing"] = missing


def drop_prefetched(items):
    """Remove subtitles found in advance that won't be used (type changed to NSFW/Other, item re-planned)."""
    for it in items:
        for v in (it.get("subs") or {}).values():
            if v.get("temp") and os.path.exists(v.get("path", "")):
                try:
                    os.remove(v["path"])
                except OSError:
                    pass


def write_nfo(item):
    """Scanarr's .nfo next to a renamed movie, and tvshow.nfo in a show's folder - never over one already there."""
    dst = item.get("dst") or ""
    try:
        if item.get("nfo"):
            p = os.path.splitext(dst)[0] + ".nfo"
            if not os.path.exists(p):
                with open(p, "w", encoding="utf-8") as f:
                    f.write(naming.movie_nfo(item["nfo"]))
        if item.get("tvnfo"):
            show_dir = os.path.dirname(os.path.dirname(dst))       # TV/[Language/]Show/Season NN/file
            p = os.path.join(show_dir, "tvshow.nfo")
            if os.path.isdir(show_dir) and not os.path.exists(p):
                with open(p, "w", encoding="utf-8") as f:
                    f.write(naming.tvshow_nfo(item["tvnfo"]))
    except OSError as e:
        log.warning("couldn't write .nfo for %s: %s", dst, e)


# ---------------------------------------------------------------- executing
def execute(items, label, cfg, osub, all_files=None, base=""):
    """Move each src -> dst safely, fetching subtitles for the ORIGINAL file first.
    items: [{"src": abs, "dst": abs, "meta": {...}, "src_rel"?: rel}]"""
    completed = config.completed_dir(cfg)
    langs = cfg.get("subtitle_languages") or []
    # 1) validate everything before touching anything
    seen = set()
    todo = []
    for it in items:
        if not os.path.isfile(it["src"]):
            if os.path.isfile(it["dst"]) and activity.library_find(it["dst"]):
                continue  # renamed in an earlier, interrupted run: nothing left to do for this one
            raise NeedsReview(f"file missing: {os.path.basename(it['src'])}", items)
        if not _under(it["dst"], completed):
            raise NeedsReview(f"target outside the Completed folder: {it['dst']}", items)
        key = os.path.normcase(it["dst"])
        if os.path.exists(it["dst"]) or key in seen:
            raise NeedsReview(f"already exists: {os.path.relpath(it['dst'], completed)}", items)
        seen.add(key)
        todo.append(it)
    results = []
    for it in todo:
        src, dst, meta = it["src"], it["dst"], it.get("meta") or {}
        notes, sub_files = [], []
        stem_src, stem_dst = os.path.splitext(src)[0], os.path.splitext(dst)[0]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        # 2) subtitles BEFORE renaming: shipped in the torrent, else OpenSubtitles by file hash + release name
        it_langs = [] if it.get("kind") in ("xxx", "other") else langs
        if not it_langs:
            drop_prefetched([it])
        bundled = _bundled_subs(it["src_rel"], all_files, it_langs) if all_files and it.get("src_rel") and it_langs else {}
        staged, limited = {}, False
        pre = it.get("subs") or {}
        for lang in it_langs:
            if lang in pre and os.path.exists(pre[lang].get("path", "")):
                staged[lang] = (pre[lang]["path"], pre[lang].get("how") or "found earlier", bool(pre[lang].get("temp")))
                continue
            if lang in bundled:
                staged[lang] = (_abs(base, bundled[lang]), "bundled", False)
                continue
            if not osub.enabled:
                notes.append(f"{lang}: no OpenSubtitles key")
                continue
            tmp = f"{stem_src}.{lang}.scanarr-part"
            try:
                got = osub.fetch(lang, src, tmp, **_sub_kw(meta))
            except subtitles.LimitReached:
                got = None
                limited = True
                notes.append(f"{lang}: daily subtitle limit reached, will retry within the hour")
            except Exception as e:
                got, err = None, str(e)[:80]
                notes.append(f"{lang}: error {err}")
            if got:
                staged[lang] = (tmp, got, True)
            else:
                if not any(n.startswith(f"{lang}: error") for n in notes):
                    notes.append(f"{lang}: not found yet, will retry daily")
                if "hash" not in meta:  # remember the file hash now, so retries never need to read the HDD
                    try:
                        meta["hash"] = os_hash(src)
                    except (OSError, ValueError):
                        pass
                activity.queue_sub(dst, lang, meta, delay=subtitles.LIMIT_PAUSE if limited else 86400)
        # 3) rename the video (a move inside the same volume = instant)
        try:
            shutil.move(src, dst)
        except Exception:
            for path, _how, temp in staged.values():  # don't leave half-done subtitle files behind
                if temp and os.path.exists(path):
                    os.remove(path)
            raise
        # 4) put subtitles next to it
        for lang, (path, how, temp) in staged.items():
            sdst = f"{stem_dst}.{lang}.srt"
            try:
                shutil.move(path, sdst) if temp else shutil.copy2(path, sdst)
                sub_files.append(sdst)
                notes.append(f"{lang}: {how}")
            except OSError as e:
                notes.append(f"{lang}: couldn't save ({e})")
        write_nfo(it)
        activity.add_rename(label, src, dst, sub_files)
        activity.library_add(dst)
        activity.log(label, "renamed", dst, "; ".join(notes))
        results.append(dst)
    return results


def _sub_kw(meta):
    kw = {"query": meta.get("query"), "release": meta.get("release")}
    if meta.get("season") is not None and meta.get("episode") is not None:
        kw.update(season=meta["season"], episode=meta["episode"])
    else:
        kw["year"] = meta.get("year")
    return kw


def _meta_for(path, cfg=None):
    """Search hints for a renamed file, from its clean name."""
    base = os.path.splitext(os.path.basename(path))[0]
    m = re.match(r"^(.*) S(\d{2})E(\d{2,3})", base)
    if m:
        return {"query": m.group(1), "season": int(m.group(2)), "episode": int(m.group(3))}
    m = re.match(r"^(.*) \((\d{4})\)$", base)
    return {"query": m.group(1), "year": int(m.group(2))} if m else {"query": base}


def subtitle_options(rid, lang, osub):
    r = activity.get_rename(rid)
    if not r or r["undone"] or not os.path.exists(r["dst"]):
        raise ValueError("file not found")
    meta = _meta_for(r["dst"])
    meta["release"] = os.path.splitext(os.path.basename(r["src"]))[0]
    try:
        meta["hash"] = os_hash(r["dst"])
    except (OSError, ValueError):
        pass
    results = osub.search(lang, moviehash=meta.get("hash"), **_sub_kw(meta))
    out = []
    for s_ in results[:20]:
        a = s_.get("attributes", {})
        out.append({"file_id": a["files"][0]["file_id"], "release": a.get("release") or a["files"][0].get("file_name"),
                    "downloads": a.get("download_count"), "hash_match": bool(a.get("moviehash_match")),
                    "machine": bool(a.get("ai_translated") or a.get("machine_translated")),
                    "hi": bool(a.get("hearing_impaired")), "fps": a.get("fps")})
    return out


def subtitle_replace(rid, lang, file_id, osub):
    r = activity.get_rename(rid)
    if not r or r["undone"] or not os.path.exists(r["dst"]):
        raise ValueError("file not found")
    dest = f"{os.path.splitext(r['dst'])[0]}.{lang}.srt"
    content = osub.download(file_id)
    tmp = dest + ".scanarr-part"
    with open(tmp, "wb") as f:
        f.write(content)
    os.replace(tmp, dest)
    subs = r["subs"] if dest in r["subs"] else r["subs"] + [dest]
    activity.set_rename_subs(rid, subs)
    activity.log(os.path.basename(r["dst"]), "subtitles", dest, f"{lang}: replaced by your choice")
    return dest


TIDY_KINDS = ("xxx", "other")


def looks_adult(label, files=()):
    """The torrent's name or one of its videos' names looks adult (naming.looks_nsfw)."""
    return naming.looks_nsfw(label) or any(naming.looks_nsfw(os.path.basename(f["name"]))
                                           for f in files if is_video(f["name"], f.get("size")))


def clear_release_junk(folder):
    """A finished Extras/Other download's own folder: the tracker's .nfo/.txt/.url and the like go (Scanarr's own
    .nfo stays). Only in a folder holding a video, so an unknown download keeps its readme."""
    if not folder or not os.path.isdir(folder):
        return
    found = [(d, n) for d, _dirs, names in os.walk(folder) for n in names]
    if not any(is_video(n) for _d, n in found):
        return
    for d, n in found:
        p = os.path.join(d, n)
        if os.path.splitext(n)[1].lower() in JUNK_LEFTOVERS and not naming.is_scanarr_nfo(p):
            try:
                os.remove(p)
            except OSError:
                pass


def tidy_rename(label, path, cfg, kind=None, parent=None, name_from=None):
    """Readable name for a finished Extras/Other download (no database): the file, or the folder and its single
    main video. Extras with a studio in the name go into Extras/<Studio>/ (setting extras_studio_folders).
    Never overwrites, stays inside Completed, and every step can be undone. Returns the new path."""
    completed = config.completed_dir(cfg)
    tops = {os.path.normcase(os.path.abspath(p)) for p in [completed] + [config.kind_dir(cfg, k) for k in config.KINDS + ["unsorted"]]}
    if not path or not os.path.exists(path) or not _under(path, completed) or os.path.normcase(os.path.abspath(path)) in tops:
        return None   # never rename Completed itself or one of its category folders
    parent = parent or os.path.dirname(path)
    isfile = os.path.isfile(path)
    if kind == "xxx" and os.path.normcase(os.path.abspath(parent)) == os.path.normcase(os.path.abspath(config.kind_dir(cfg, "other"))):
        parent = config.kind_dir(cfg, "xxx")             # turned out adult: Extras, not Other
    if kind == "xxx" and not isfile:                     # one video and nothing else: no folder around it
        files = [os.path.join(d, n) for d, _dirs, names in os.walk(path) for n in names]
        if len(files) == 1 and is_video(files[0], os.path.getsize(files[0])):
            dst = tidy_rename(label, files[0], cfg, kind, parent=parent, name_from=os.path.basename(path))
            _cleanup_empty(path, stop_at=os.path.dirname(path))   # never the category folder itself
            return dst or path
    studio, new = naming.tidy_parts(name_from or (os.path.splitext(os.path.basename(path))[0] if isfile else os.path.basename(path)))
    if (kind == "xxx" and studio and cfg.get("extras_studio_folders", True)
            and os.path.normcase(os.path.abspath(parent)) == os.path.normcase(os.path.abspath(config.kind_dir(cfg, "xxx")))):
        parent = os.path.join(parent, studio)            # Extras/<Studio>/Studio - Title (2023)
    if isfile:
        ext = os.path.splitext(path)[1].lower()
        dst = os.path.join(parent, new + ext)
        if os.path.normcase(dst) == os.path.normcase(path) or os.path.exists(dst):
            return None
        os.makedirs(parent, exist_ok=True)
        shutil.move(path, dst)
        activity.add_rename(label, path, dst, [])
        activity.log(label, "renamed", dst, "tidied name")
        return dst
    vids = []
    for root, _dirs, names in os.walk(path):
        vids += [os.path.join(root, n) for n in names if is_video(n, os.path.getsize(os.path.join(root, n)))]
    if len(vids) == 1:                                   # one main video: give it the same name
        v = vids[0]
        vdst = os.path.join(os.path.dirname(v), new + os.path.splitext(v)[1].lower())
        if os.path.normcase(vdst) != os.path.normcase(v) and not os.path.exists(vdst):
            shutil.move(v, vdst)
            activity.add_rename(label, v, vdst, [])
    dst = os.path.join(parent, new)
    if os.path.normcase(dst) == os.path.normcase(path) or os.path.exists(dst):
        return path
    os.makedirs(parent, exist_ok=True)
    shutil.move(path, dst)
    activity.add_rename(label, path, dst, [])
    activity.log(label, "renamed", dst, "tidied name")
    return dst


def _undo_target(src, cfg):
    """Where an undone file goes. A movie/episode that came from Incoming goes to Unsorted (same name), so
    Organize now - or Needs review - can handle it again; nothing processes Incoming once its torrent is gone.
    Anything else (a re-organized library file, a tidied Extras name) goes back exactly where it was."""
    subs = cfg.get("subfolders") or {}
    incoming, unsorted = subs.get("incoming") or "Incoming", subs.get("unsorted") or "Unsorted"
    parts = re.split(r"[\\/]", os.path.normpath(src))
    for i in range(len(parts) - 2, 0, -1):
        if parts[i].lower() == incoming.lower():
            root = os.sep.join(parts[:i]) or os.sep
            return os.path.join(root, unsorted, os.path.basename(src)), True
    return src, False


def undo(rid, cfg=None):
    folderguard.guard()
    r = activity.get_rename(rid)
    if not r or r["undone"]:
        raise ValueError("nothing to undo")
    if not os.path.exists(r["dst"]):
        raise ValueError("renamed file no longer exists")
    target, to_unsorted = _undo_target(r["src"], cfg if cfg is not None else config.load())
    if os.path.exists(target):
        raise ValueError(f"{'Unsorted already has' if to_unsorted else 'the original path is occupied by'} a file with that name")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.move(r["dst"], target)
    for s in r["subs"]:
        if os.path.exists(s):
            lang = s.rsplit(".", 2)[-2]
            shutil.move(s, f"{os.path.splitext(target)[0]}.{lang}.srt")
    nfo = os.path.splitext(r["dst"])[0] + ".nfo"
    if os.path.exists(nfo) and naming.is_scanarr_nfo(nfo):   # Scanarr's own .nfo goes with the name it described
        try:
            os.remove(nfo)
        except OSError:
            pass
    _cleanup_empty(os.path.dirname(r["dst"]))
    activity.move_subs_queue(r["dst"], target)
    activity.library_remove(r["dst"])
    activity.mark_undone(rid)
    if to_unsorted:
        # waits in Needs review with the old name filled in: fix it and approve. While it waits, Unsorted
        # leaves it alone - otherwise it would get the same (wrong) name straight back.
        kind = "tv" if re.search(r"S\d\dE\d\d", os.path.basename(r["dst"]), re.I) else "movies"
        activity.add_review(os.path.basename(target), "", kind, "undone: fix the name and approve",
                            [{"src": target, "dst": r["dst"]}])
    activity.log(r["label"], "undone", target, f"restored from {os.path.basename(r['dst'])}" +
                 (" - in Unsorted and Needs review" if to_unsorted else ""))
    return to_unsorted


def _cleanup_empty(d, stop_at=None):
    """Remove folders left empty - also ones holding nothing but Scanarr's own .nfo (a show's tvshow.nfo)."""
    try:
        while d and os.path.isdir(d) and d != stop_at:
            names = os.listdir(d)
            if names and not all(n.lower().endswith(".nfo") and naming.is_scanarr_nfo(os.path.join(d, n)) for n in names):
                break
            for n in names:
                os.remove(os.path.join(d, n))
            os.rmdir(d)
            d = os.path.dirname(d)
    except OSError:
        pass


# ---------------------------------------------------------------- qBittorrent passes
def guard_pass(qb, cfg, rev, torrents=None, removed=None):
    """Block movie/TV torrents that contain executables (classic fake-release malware)."""
    removed = removed if removed is not None else set()
    if not cfg.get("guard", True):
        return removed
    for t in torrents if torrents is not None else qb.list():
        if CHECKED_TAG in _tags(t) or DONE_TAG in _tags(t) or PEEK_TAG in _tags(t):
            continue  # peeks are shown to you with warnings; checked again once you start them
        known = rev.get(t.get("category"))
        if known and known not in config.VIDEO_KINDS:
            continue  # software etc. may legitimately contain .exe
        if not known and not (cfg.get("process_external", True) and is_external(t, rev)):
            continue
        files = qb.files(t["hash"])
        if not files:  # metadata not downloaded yet
            continue
        if not known and external_kind(t, files) not in config.VIDEO_KINDS:
            qb.add_tag(t["hash"], CHECKED_TAG)
            continue
        bad = [f["name"] for f in files if os.path.splitext(f["name"])[1].lower() in DANGEROUS_EXT]
        if bad:
            qb.delete(t["hash"], delete_files=True)
            removed.add(t["hash"])
            activity.log(t["name"], "blocked", "", f"fake release, contains {os.path.basename(bad[0])} - removed")
            _notify(cfg, "Scanarr blocked a fake download", t["name"], "warning")
            log.warning("blocked %s (%s)", t["name"], bad[0])
        else:
            qb.add_tag(t["hash"], CHECKED_TAG)
    return removed


def peek_info(files, kind):
    """File list + warnings for the Peek dialog."""
    out, warns = [], []
    for i, f in enumerate(files):
        ext = os.path.splitext(f["name"])[1].lower()
        item = {"id": f.get("index", i), "name": f["name"], "size": f["size"],
                "video": is_video(f["name"]), "danger": ext in DANGEROUS_EXT,
                "archive": ext in ARCHIVE_EXT, "sample": "sample" in f["name"].lower()}
        out.append(item)
    if any(f["danger"] for f in out) and kind in config.VIDEO_KINDS:
        warns.append("Contains a program file (" + next(os.path.basename(f["name"]) for f in out if f["danger"]) +
                     "). A movie or show never needs one: this is almost certainly fake or malware.")
    if any(f["archive"] for f in out) and kind in config.VIDEO_KINDS:
        warns.append("Video is packed in an archive (.rar/.zip). Often password-protected or fake.")
    if any("password" in f["name"].lower() for f in out):
        warns.append("Mentions a password - usually a scam.")
    if kind in config.VIDEO_KINDS and not any(f["video"] and not f["sample"] for f in out):
        warns.append("No video file found.")
    return out, warns


def peek_cleanup(qb, torrents=None, removed=None):
    removed = removed if removed is not None else set()
    now = time.time()
    for t in torrents if torrents is not None else qb.list():
        if t["hash"] in removed:
            continue
        if PEEK_TAG in _tags(t) and now - (t.get("added_on") or now) > PEEK_MAX_AGE:
            qb.delete(t["hash"], delete_files=True)
            removed.add(t["hash"])
    return removed


def dead_pass(qb, cfg, rev, torrents=None, removed=None):
    removed = removed if removed is not None else set()
    hours = float(cfg.get("dead_hours") or 0)
    if hours <= 0:
        return removed
    now = time.time()
    for t in torrents if torrents is not None else qb.list():
        if t["hash"] in removed or t.get("category") not in rev or t.get("progress", 0) >= 1 or DEAD_TAG in _tags(t) or PEEK_TAG in _tags(t):
            continue
        if t.get("state") not in ("stalledDL", "metaDL", "forcedMetaDL", "downloading"):
            continue
        if t.get("state") == "downloading" and (t.get("dlspeed") or 0) > 0:
            continue
        idle_since = max(t.get("last_activity") or 0, t.get("added_on") or 0)
        if now - idle_since < hours * 3600:
            continue
        if cfg.get("dead_action") == "remove":
            qb.delete(t["hash"], delete_files=True)
            removed.add(t["hash"])
            activity.log(t["name"], "dead", "", f"no progress for {hours:g}h - removed")
        else:
            qb.add_tag(t["hash"], DEAD_TAG)
            activity.log(t["name"], "dead", "", f"no progress for {hours:g}h - flagged")
    return removed


def _ready(t, files, base, cfg):
    """Finished AND moved out of temp AND every wanted file on disk at full size."""
    if t.get("progress", 0) < 1 or t.get("state") in ("moving", "checkingUP", "checkingDL", "checkingResumeData"):
        return False
    temp = cfg["folders"].get("temp")
    if temp and _under(base, temp):
        return False
    for f in files:
        if f.get("priority", 1) == 0:
            continue
        p = _abs(base, f["name"])
        if not os.path.isfile(p) or os.path.getsize(p) != f["size"]:
            return False
    return True


_active = {"ok": False, "paths": []}   # where qBittorrent's torrents are this cycle (Unsorted leaves those alone)


def note_torrents(cfg, torrents):
    """Remember every torrent's files' location (from qBit's list - no disk access), so Unsorted never
    touches a torrent that's still in qBittorrent; completed_pass handles those with the torrent's own info."""
    pm = cfg.get("path_map") or {}
    paths = []
    for t in torrents:
        p = map_path(t.get("content_path") or "", pm)
        if p:
            paths.append(os.path.normcase(os.path.abspath(p)))
    _active.update(ok=True, paths=paths)


def _in_torrent(path):
    p = os.path.normcase(os.path.abspath(path))
    return any(p == a or p.startswith(a.rstrip(os.sep) + os.sep) for a in _active["paths"])


def route_pass(qb, cfg, rev, torrents, removed=()):
    """Torrents added directly in qBittorrent (no category): download in Temp/QBit and, for movies/TV,
    finish in Unsorted - the same path as Scanarr's own downloads. Changes paths only, moves nothing now."""
    if not cfg.get("process_external", True):
        return 0
    n = 0
    for t in torrents:
        if t["hash"] in removed or ROUTED_TAG in _tags(t) or PEEK_TAG in _tags(t) or t.get("progress", 0) >= 1:
            continue
        if not is_external(t, rev):
            continue
        files = qb.files(t["hash"])
        if not files:          # metadata not downloaded yet: decide next cycle
            continue
        kind = external_kind(t, files)
        try:
            qb.set_paths(t["hash"], save=unmap_path(config.save_dir(cfg, kind), cfg) if kind in config.VIDEO_KINDS else None,
                         download=unmap_path(config.temp_dir(cfg, "qbit"), cfg))
            qb.add_tag(t["hash"], ROUTED_TAG)
            n += 1
        except Exception as e:
            log.warning("couldn't set folders for %s: %s", t.get("name"), e)
    return n


def unmap_path(p, cfg):
    return config.unmap_path(p, cfg.get("path_map")) if p else p


def completed_pass(qb, osub, tmdb, cfg, rev, torrents=None, removed=()):
    done = 0
    for t in torrents if torrents is not None else qb.list():
        if t["hash"] in removed:
            continue
        tags = _tags(t)
        if DONE_TAG in tags or REVIEW_TAG in tags or PEEK_TAG in tags or t.get("progress", 0) < 1:
            continue
        if not rev.get(t.get("category")) and not (cfg.get("process_external", True) and is_external(t, rev)):
            continue
        bo = _backoff.get(t["hash"])
        if bo and time.time() < bo["until"]:
            continue
        files = [f for f in qb.files(t["hash"]) if f.get("priority", 1) != 0]
        kind = kind_of(t, files, cfg, rev)
        if not kind:
            continue
        base = map_path(t.get("save_path") or "", cfg.get("path_map") or {})
        if t.get("state") in ("moving", "checkingUP", "checkingDL", "checkingResumeData"):
            continue  # qBit is still busy; no disk checks until it's done
        if not _ready(t, files, base, cfg):
            n = (bo or {}).get("n", 0) + 1
            if n >= MAX_NOT_READY:  # stop checking the disk; let the user decide
                _backoff.pop(t["hash"], None)
                activity.add_review(t["name"], t["hash"], kind or "other",
                                    "finished in qBittorrent but the files aren't complete on disk", [])
                activity.log(t["name"], "review", base, "files not found on disk")
                qb.add_tag(t["hash"], REVIEW_TAG)
            else:
                _backoff[t["hash"]] = {"n": n, "until": time.time() + min(60 * 2 ** n, 3600)}
            continue
        _backoff.pop(t["hash"], None)
        try:
            if kind in config.VIDEO_KINDS:
                items, kind = plan_any(t["name"], files, kind, cfg, tmdb, base=base)
                for it in items:
                    it["src"] = _abs(base, it["src_rel"])
                if cfg.get("approve_moves", True):
                    prefetch_subs(items, cfg, osub, files, base)
                    raise NeedsReview("", items)       # Ask me first: waits in Library > Unsorted for Organize
                ready = execute(items, t["name"], cfg, osub, files, base)
                _notify_done(cfg, t["name"], ready)
                if cfg.get("auto_remove", True):
                    qb.delete(t["hash"], delete_files=True)  # videos already moved out; clears junk
                else:
                    qb.add_tag(t["hash"], DONE_TAG)
            else:
                if kind == "other" and not memory.rule(naming.studio_key(t["name"])) and looks_adult(t["name"], files):
                    kind = "xxx"                    # added as Other, but it's adult: Extras, like Movies/TV
                where = map_path(t.get("content_path") or "", cfg.get("path_map") or {}) or base
                activity.log(t["name"], "completed", where,
                             "added in qBit, left where it was saved" if kind == "external-other" else kindlabel(kind))
                if cfg.get("auto_remove", True):
                    qb.delete(t["hash"], delete_files=False)  # keep the files, stop seeding
                    if kind in TIDY_KINDS and t.get("content_path"):
                        clear_release_junk(where)   # the tracker's .nfo/.txt, as Movies and TV lose them
                    if kind in TIDY_KINDS and cfg.get("tidy_names", True) and t.get("content_path"):
                        try:
                            where = tidy_rename(t["name"], where, cfg, kind) or where   # only once qBit has let go of the files
                        except Exception as e:
                            activity.log(t["name"], "error", where, f"couldn't tidy the name: {e}"[:200])
                else:
                    qb.add_tag(t["hash"], DONE_TAG)
                if kind not in ("external-other", "xxx"):   # Extras stay discreet: no titles on the lock screen
                    _notify_done(cfg, t["name"], [where], kindlabel(kind))
            done += 1
        except NeedsReview as e:
            items = e.args[1] if len(e.args) > 1 else []
            for it in items:
                it.setdefault("src", _abs(base, it.get("src_rel", "")))
            activity.add_review(t["name"], t["hash"], kind, e.args[0], items)
            activity.log(t["name"], "review", "", e.args[0] or "ready to organize")
            if e.args[0]:
                _notify(cfg, "Scanarr: needs your review", f"{t['name']}: {e.args[0]}", "eyes")
            elif kind != "xxx":
                _notify(cfg, "Scanarr: ready to organize", t["name"], "inbox_tray")
            qb.add_tag(t["hash"], REVIEW_TAG)
            try:
                qb.control("stop", [t["hash"]])  # no seeding while it waits
            except Exception:
                pass
        except Exception as e:
            log.exception("failed processing %s", t.get("name"))
            msg = str(e)[:300]
            _backoff[t["hash"]] = {"n": 0, "until": time.time() + 3600}  # retry in an hour, not every poll
            if _last_error.get(t["hash"]) != msg:
                _last_error[t["hash"]] = msg
                activity.log(t["name"], "error", "", msg)
    return done


def external_kind(t, files):
    """Type for a torrent added directly in qBit (no Scanarr category), guessed from its files."""
    vids = [f for f in files if is_video(f["name"], f["size"])]
    if not vids:
        return "external-other"
    names = " ".join([t.get("name", "")] + [f["name"] for f in vids])
    return "tv" if re.search(r"S\d{1,2}E\d{1,3}|\bS\d{1,2}\b|season\s?\d|\d{1,2}x\d{2}", names, re.I) else "movies"


def is_external(t, rev):
    """Added directly in qBit by you: no category at all. Torrents with ANOTHER app's category are never touched."""
    return not t.get("category") and t.get("category") not in rev


def kind_of(t, files, cfg, rev):
    k = rev.get(t.get("category"))
    if k:
        return k
    if cfg.get("process_external", True) and is_external(t, rev):
        return external_kind(t, files)
    return None


def _notify(cfg, title, msg, tags):
    from .watch import notify
    notify(cfg, title, msg, tags)


def _notify_done(cfg, label, paths, kind_label=None):
    """Push "ready" to the phone once a download is renamed and on disk (the HDD is awake right now anyway)."""
    if not cfg.get("notify_done", True) or not paths:
        return
    try:
        names = [os.path.splitext(os.path.basename(p))[0] if os.path.isfile(p) else os.path.basename(p) for p in paths if p]
        langs = set()
        for p in paths:
            if p and os.path.isfile(p):
                stem = os.path.splitext(p)[0]
                for lang in cfg.get("subtitle_languages") or []:
                    if os.path.exists(f"{stem}.{lang}.srt"):
                        langs.add(lang.upper())
        title = names[0] if len(names) == 1 else f"{names[0]} +{len(names) - 1} more"
        bits = [b for b in (kind_label, f"subs {', '.join(sorted(langs))}" if langs else None) if b]
        _notify(cfg, f"Ready: {title}"[:200], " · ".join(bits) or "Downloaded and renamed", "white_check_mark")
    except Exception as e:  # a notification must never break processing
        log.warning("ready notification failed for %s: %s", label, e)


def kindlabel(k):
    return {"audio": "Audio", "books": "Books", "software": "Software", "games": "Games",
            "xxx": "Extras", "other": "Other"}.get(k, k)


# ---------------------------------------------------------------- Unsorted drop folder
NOTE_SUFFIX = ".scanarr.json"     # "<video>.scanarr.json" or "<folder>/.scanarr.json": what the source knew
JUNK_LEFTOVERS = {".nfo", ".txt", ".url", ".sfv", ".md5", ".srr", ".website"}


def read_note(video, root):
    """The note a source left with a file in Unsorted (YouTube download, CSV import...): next to the file,
    else in its folder (up to Unsorted itself). {} when there's none or it can't be read."""
    cands = [video + NOTE_SUFFIX]
    d = os.path.dirname(video)
    while d and _under(d, root) and os.path.normcase(d) != os.path.normcase(root):
        cands.append(os.path.join(d, NOTE_SUFFIX))
        d = os.path.dirname(d)
    for c in cands:
        try:
            with open(c, encoding="utf-8") as f:
                n = json.load(f)
            if isinstance(n, dict):
                n["_path"] = c
                return n
        except (OSError, ValueError):
            continue
    return {}


def _clear_leftovers(folder, root):
    """After its video is filed: release .nfo/.txt and the like in that download's own folder go, then the
    folder if it's empty. Only inside Unsorted, never Unsorted itself, never while another video is left."""
    if not folder or os.path.normcase(folder) == os.path.normcase(root) or not _under(folder, root):
        return
    for dirpath, _dirs, names in os.walk(folder):
        if any(is_video(n) for n in names):
            return
    for dirpath, _dirs, names in os.walk(folder, topdown=False):
        for n in names:
            p = os.path.join(dirpath, n)
            ext = os.path.splitext(n)[1].lower()
            if (ext in JUNK_LEFTOVERS and not naming.is_scanarr_nfo(p)) or n.endswith(NOTE_SUFFIX) or n == NOTE_SUFFIX:
                try:
                    os.remove(p)
                except OSError:
                    pass
        _cleanup_empty(dirpath, stop_at=root)


def _unsorted_candidates(root, now):
    out = []
    for dirpath, _dirs, names in os.walk(root):
        for n in names:
            p = os.path.join(dirpath, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if is_video(n, st.st_size) and now - st.st_mtime >= STABLE_SECONDS:
                out.append((p, n, st.st_size))
    out.sort()
    return out


def unsorted_pass(osub, tmdb, cfg):
    """Sort what's in the Unsorted folder, at most BATCH_ITEMS files / BATCH_SECONDS per run.
    A 16 TB catch-up therefore runs part by part: downloads keep being handled in between,
    and the status bar shows how far it is."""
    _more["unsorted"] = False
    root = config.kind_dir(cfg, "unsorted")
    if not _active["ok"] or not os.path.isdir(root):
        return 0               # don't know yet which files are still torrents in qBittorrent
    start = time.time()
    reviewed = activity.reviewed_paths()
    todo = [c for c in _unsorted_candidates(root, start) if c[0] not in reviewed and not _in_torrent(c[0])]
    if not todo:
        return 0
    total, done, tried = len(todo), 0, 0
    for i, (p, n, size) in enumerate(todo):
        if i >= BATCH_ITEMS or time.time() - start > BATCH_SECONDS:
            _more["unsorted"] = True
            break
        tried = i + 1
        set_progress("Sorting Unsorted", i, total, n)
        note = read_note(p, root)
        kind = note.get("kind") if note.get("kind") in config.VIDEO_KINDS + ("xxx", "other") else \
            ("tv" if re.search(r"S\d{1,2}E\d{1,3}|\d{1,2}x\d{2}", n, re.I) else "movies")
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        try:
            items, kind = plan_any(os.path.splitext(n)[0], [{"name": rel, "size": size}], kind, cfg, tmdb, note=note,
                                   base=root)
            for it in items:
                it["src"] = p
                if note.get("returned"):
                    it["returned"] = True
            if cfg.get("approve_moves", True):
                stem = os.path.splitext(n)[0]
                shipped = [{"name": (os.path.dirname(rel) + "/" if os.path.dirname(rel) else "") + x, "size": 1}
                           for x in os.listdir(os.path.dirname(p)) if x.lower().endswith(".srt") and x.startswith(stem + ".")]
                prefetch_subs(items, cfg, osub, [{"name": rel, "size": size}] + shipped, root)
                raise NeedsReview("", items)
            stem = os.path.splitext(n)[0]
            subs = [x for x in os.listdir(os.path.dirname(p)) if x.lower().endswith(".srt") and x.startswith(stem + ".")]
            rel_dir = os.path.dirname(rel)
            shipped = [{"name": (rel_dir + "/" if rel_dir else "") + x, "size": 1} for x in subs]
            execute(items, note.get("title") or n, cfg, osub, all_files=[{"name": rel, "size": size}] + shipped, base=root)
            for x in subs:                       # copied next to the renamed video: the originals go
                try:
                    os.remove(os.path.join(os.path.dirname(p), x))
                except OSError:
                    pass
            if note.get("_path") and note["_path"] == p + NOTE_SUFFIX:
                try:
                    os.remove(note["_path"])
                except OSError:
                    pass
            _clear_leftovers(os.path.dirname(p), root)
            _cleanup_empty(os.path.dirname(p), stop_at=root)
            done += 1
        except NeedsReview as e:
            items = e.args[1] if len(e.args) > 1 else []
            for it in items:
                it["src"] = p
                if note.get("returned"):          # also when the plan has a problem to fix: it's still a Returned file
                    it["returned"] = True
            if items:
                activity.add_review(n, "", kind, e.args[0], items)
                activity.log(n, "review", "", e.args[0] or "ready to organize")
        except Exception as e:  # one bad file must not stop the rest
            log.warning("couldn't sort %s: %s", p, e)
            activity.log(n, "error", "", f"Unsorted: {e}"[:200])
    left = total - tried
    if left:
        log.info("Unsorted: %d sorted this round, %d left - continuing next round", done, left)
    activity.kv_set_json("unsorted_progress", {"left": left, "ts": time.time()})
    set_progress()
    return done


# ---------------------------------------------------------------- subtitle retries
def _staged_dir():
    d = os.path.join(config.CONFIG_DIR, "subs-staged")  # on the SSD with the rest of Scanarr's data
    os.makedirs(d, exist_ok=True)
    return d


def subs_search_pass(osub, cfg):
    """Network only: search with the stored file hash + name and park finds on the SSD.
    The HDD isn't touched until it's awake anyway (see subs_deliver_pass)."""
    if not osub.enabled:
        return
    days = float(cfg.get("subtitle_retry_days") or 7)
    for s_ in activity.due_subs():
        meta, lang = s_["meta"], s_["lang"]
        kw = _sub_kw(meta)
        staged = os.path.join(_staged_dir(), f"{s_['id']}.{lang}.srt")
        try:
            got = osub.fetch(lang, None, staged, moviehash=meta.get("hash"), **kw)
        except subtitles.LimitReached:
            activity.sub_retry_later(s_["id"], delay=subtitles.LIMIT_PAUSE)    # not a failed try: check again soon
            continue
        except Exception as e:
            log.info("subtitle retry failed for %s: %s", s_["video"], e)
            got = None
        if got:
            activity.sub_ready(s_["id"], staged)
            activity.log(os.path.basename(s_["video"]), "subtitles", "", f"{lang}: found ({got}), saving when the HDD is next awake")
        elif time.time() - s_["first_try"] > days * 86400:
            activity.drop_sub(s_["id"])
            activity.log(os.path.basename(s_["video"]), "subtitles", "", f"{lang}: gave up after {days:g} days")
        else:
            activity.sub_retry_later(s_["id"])


def subs_deliver_pass():
    """HDD: move subtitles found earlier next to their videos."""
    for s_ in activity.ready_subs():
        video, lang, staged = s_["video"], s_["lang"], s_["ready_path"]
        dest = f"{os.path.splitext(video)[0]}.{lang}.srt"
        try:
            if os.path.exists(video) and not os.path.exists(dest) and os.path.exists(staged):
                shutil.move(staged, dest)
                activity.log(os.path.basename(video), "subtitles", dest, f"{lang}: saved")
            elif os.path.exists(staged):
                os.remove(staged)
        except OSError as e:
            log.warning("couldn't save subtitle for %s: %s", video, e)
            continue
        activity.drop_sub(s_["id"])


def _walk_videos(root, cache=None, fresh=None):
    """Walk a folder tree for videos. With a cache (folder -> modified time, files, subfolders),
    folders that haven't changed since the last scan aren't re-read - only their time is checked."""
    stack, now = [root], time.time()
    while stack:
        d = stack.pop()
        try:
            mt = os.stat(d).st_mtime_ns
        except OSError:
            continue
        c = cache.get(d) if cache is not None else None
        # trust the cache only if the folder was last listed well after it changed (coarse clocks on exFAT/SMB)
        if c and c[0] == mt and c[1] > mt / 1e9 + 2:
            files, subs, seen = c[2], c[3], c[1]
        else:
            files, subs, seen = [], [], now
            try:
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if not e.name.startswith((".", "@")):   # skip .Trash, @eaDir (NAS thumbnails) etc.
                                    subs.append(e.name)
                            elif is_video(e.name):
                                files.append(e.name)
                        except OSError:
                            continue
            except OSError as ex:
                log.info("library index: can't read %s: %s", d, ex)
                continue
        if fresh is not None:
            fresh[d] = (mt, seen, files, subs)
        for n in files:
            yield os.path.join(d, n)
        stack += [os.path.join(d, n) for n in subs]


def _dir_size(path, cap=5000):
    """Total size of a folder in Completed (one stat per file; only runs while the HDD is awake anyway).
    None for very big folders, so a huge TV show doesn't slow housekeeping down."""
    total, n = 0, 0
    for root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if not d.startswith((".", "@"))]
        for name in names:
            n += 1
            if n > cap:
                return None
            try:
                total += os.stat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def folder_index(cfg):
    """What's in each Completed category folder (top level only: one listing per folder), kept in the
    database so the Downloads view shows real folders and counts without waking the HDD later."""
    out = {}
    for k in config.KINDS:
        d = config.kind_dir(cfg, k)
        items = []
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.name.startswith((".", "@")) or e.name.endswith((".srt", ".nfo", ".jpg", ".png", ".txt")):
                        continue
                    try:
                        isdir = e.is_dir(follow_symlinks=False)
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    items.append({"name": e.name, "dir": isdir, "size": _dir_size(e.path) if isdir else st.st_size,
                                  "mtime": int(st.st_mtime)})
        except OSError:
            items = None                                   # folder doesn't exist (yet)
        out[k] = {"path": d, "name": os.path.basename(d.rstrip("\\/")), "items": items}
    activity.kv_set_json("folder_index", {"ts": time.time(), "folders": out})
    return out


def library_scan(cfg, full=False):
    """Refresh the SSD index of Movies/TV (used for 'already in library'). Only runs while the HDD is awake.
    Unchanged folders are skipped unless full=True."""
    paths, fresh = [], {}
    cache = {} if full else activity.dircache_all()
    set_progress("Indexing library", 0, None, "")
    try:
        for k in config.VIDEO_KINDS:
            for p in _walk_videos(config.kind_dir(cfg, k), cache, fresh):
                paths.append(p)
                if len(paths) % 500 == 0:
                    set_progress("Indexing library", len(paths), None, os.path.basename(os.path.dirname(p)))
        activity.library_replace(paths)
        activity.dircache_replace(fresh)
        activity.kv_set_json("library_stats", {"files": len(paths), "folders": len(fresh), "ts": time.time(),
                                               "full": bool(full or not cache)})
    finally:
        set_progress()


# ---------------------------------------------------------------- file change events (Linux / NAS)
_events = {"unsorted_dirty": False, "last": 0.0, "roots": {}}


def _on_change(kind, p):
    if kind == "overflow":                      # too many changes at once: rescan next time the HDD is awake
        activity.kv_set("library_scan_day", "")
        return
    r = _events["roots"]
    norm = os.path.normcase(p)
    if r.get("unsorted") and (norm + os.sep).startswith(os.path.normcase(r["unsorted"]) + os.sep):
        if kind in ("add", "dir"):              # ignore our own clean-up of Unsorted
            _events.update(unsorted_dirty=True, last=time.time())
        return
    if kind == "add":
        if is_video(os.path.basename(p)):
            activity.library_add(p)
    elif kind == "remove":
        if is_video(os.path.basename(p)):
            activity.library_remove(p)
    elif kind == "rmdir":
        activity.library_remove_under(p)
    elif kind == "dir":                         # a whole folder moved in
        for v in _walk_videos(p):
            activity.library_add(v)


def start_watching(cfg):
    """Called while the HDD is awake. Returns True if change events are active."""
    roots = {k: config.kind_dir(cfg, k) for k in (*config.VIDEO_KINDS, "unsorted")}
    for d in roots.values():
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
    _events["roots"] = roots
    return fswatch.ensure(list(roots.values()), _on_change)


def unsorted_due(now=None):
    """Something landed in Unsorted (reported by the kernel) and has been quiet long enough."""
    now = now or time.time()
    return _events["unsorted_dirty"] and now - _events["last"] >= STABLE_SECONDS + 5


def move_legacy_xxx(cfg):
    """Before 1.2.0 adult downloads went to Completed/XXX. Move them into the new folder (Extras) once,
    while the HDD is awake anyway. Never overwrites: anything with a name clash stays where it is."""
    old, new = os.path.join(config.completed_dir(cfg), "XXX"), config.kind_dir(cfg, "xxx")
    if os.path.normcase(os.path.abspath(old)) == os.path.normcase(os.path.abspath(new)) or not os.path.isdir(old):
        return 0
    moved = 0
    os.makedirs(new, exist_ok=True)
    for n in os.listdir(old):
        src, dst = os.path.join(old, n), os.path.join(new, n)
        if os.path.exists(dst):
            continue
        try:
            shutil.move(src, dst)
            moved += 1
        except OSError as e:
            log.warning("couldn't move %s: %s", src, e)
    _cleanup_empty(old)
    if moved:
        activity.log("Folder renamed", "completed", new, f"moved {moved} item(s) from XXX to {os.path.basename(new)}")
    return moved


def migrate_incoming(cfg):
    """1.5 retired Incoming: finished movie/TV downloads land in Unsorted. Anything left in Incoming that no
    torrent still owns moves to Unsorted (same disk: instant), and Incoming goes once it's empty."""
    inc = config.kind_dir(cfg, "incoming")
    if not _active["ok"] or not os.path.isdir(inc):
        return 0
    dst_root = config.kind_dir(cfg, "unsorted")
    moved = 0
    for n in sorted(os.listdir(inc)):
        src = os.path.join(inc, n)
        if n.startswith((".", "@")) or _in_torrent(src):
            continue
        dst = os.path.join(dst_root, n)
        if os.path.exists(dst):
            continue
        try:
            os.makedirs(dst_root, exist_ok=True)
            shutil.move(src, dst)
            moved += 1
        except OSError as e:
            log.warning("moving %s from Incoming to Unsorted: %s", n, e)
    if moved:
        activity.log("Incoming", "moved", dst_root, f"{moved} item(s) moved from Incoming to Unsorted (Incoming is no longer used)")
        _events["unsorted_dirty"] = True
    try:
        if not [x for x in os.listdir(inc) if not x.startswith((".", "@"))]:
            shutil.rmtree(inc, ignore_errors=True)
    except OSError:
        pass
    return moved


def awake_housekeeping(osub, tmdb, cfg):
    """Everything that needs the HDD but isn't urgent. Runs only when the HDD is already spinning
    (a download just finished), on "Check now", or at the daily time if you chose that."""
    if folderguard.check(cfg, deep=True):     # the disk is awake now anyway: read the marker files
        return 0
    watching = start_watching(cfg)
    try:
        migrate_incoming(cfg)
    except Exception as e:
        log.warning("Incoming -> Unsorted: %s", e)
    _events["unsorted_dirty"] = False
    done = unsorted_pass(osub, tmdb, cfg)
    subs_deliver_pass()
    today = time.strftime("%Y-%m-%d")
    last_full = (activity.kv_json("library_stats") or {}).get("ts", 0)
    if activity.kv_get("library_scan_day") != today:
        # with change events the index keeps itself current: a full check once a week is enough
        if not watching or time.time() - last_full > 7 * 86400 or not activity.kv_get("library_scan_day"):
            library_scan(cfg)
        activity.kv_set("library_scan_day", today)
    try:
        move_legacy_xxx(cfg)
    except Exception as e:
        log.warning("moving the old XXX folder: %s", e)
    try:
        folder_index(cfg)          # 8 folder listings: real counts for the Downloads view
    except Exception as e:
        log.warning("folder index: %s", e)
    return done


def refresh_index(cfg=None):
    """After a rename: update the Files overview (the HDD is awake anyway). Never raises."""
    try:
        cfg = folders.attach(dict(cfg or config.load())) if not (cfg or {}).get("folders") else cfg
        folder_index(cfg)
        return True
    except Exception as e:
        log.info("folder index after rename: %s", e)
        return False


# ---------------------------------------------------------------- disk-full guard
DISKFULL_TAG = "scanarr-diskfull"
ACTIVE_DL = {"downloading", "stalledDL", "metaDL", "forcedDL", "queuedDL", "checkingDL", "allocating", "forcedMetaDL"}


def disk_guard_pass(qb, cfg, torrents):
    """Pause downloads before a disk fills up (a full disk corrupts downloads and can upset the NAS),
    resume them by themselves once there's room again. Never reads the HDD: qBittorrent reports
    Completed's free space, Temp is checked directly (SSD)."""
    limit = float(cfg.get("disk_guard_gb") or 0) * 1024 ** 3
    if limit <= 0:
        return None
    free = {}
    try:
        free["Completed"] = qb.free_space()
    except Exception:
        pass
    t = (cfg.get("folders") or {}).get("temp")
    if t:
        try:
            free["Temp"] = free_bytes(t)
        except OSError:
            pass
    free = {k: v for k, v in free.items() if isinstance(v, (int, float))}
    if not free:
        return None
    low = [k for k, v in free.items() if v < limit]
    paused = [x for x in torrents if DISKFULL_TAG in (x.get("tags") or "").split(", ")]
    if low:
        todo = [x["hash"] for x in torrents if x.get("state") in ACTIVE_DL and x not in paused]
        if todo:
            qb.control("stop", todo)
            for h in todo:
                qb.add_tag(h, DISKFULL_TAG)
            names = " and ".join(low)
            msg = f"{len(todo)} download(s) paused: less than {limit / 1024**3:g} GB free in {names}. They resume by themselves when there's room."
            activity.log("Disk almost full", "paused", "", msg)
            from . import watch
            watch.notify(cfg, "Scanarr: disk almost full", msg, tags="warning")
        return low
    if paused and all(v > limit + 5 * 1024 ** 3 for v in free.values()):   # 5 GB margin: no on/off flapping
        hs = [x["hash"] for x in paused]
        qb.control("start", hs)
        for h in hs:
            qb.remove_tag(h, DISKFULL_TAG)
        activity.log("Disk space OK again", "resumed", "", f"{len(hs)} download(s) resumed")
    return []


_fg = {"lost": []}


def folder_guard_pass(qb, cfg, torrents):
    """Collection/Temp missing (disk not mounted)? Pause downloads and tell you once; resume when it's back."""
    try:
        lost = folderguard.check(cfg)
    except Exception as e:
        log.warning("folder check: %s", e)
        return False
    try:
        n = folderguard.pause_pass(qb, torrents, lost)
    except Exception as e:
        log.warning("pausing for a missing folder: %s", e)
        n = []
    was, _fg["lost"] = _fg["lost"], lost
    if lost and lost != was:
        msg = folderguard.message(lost) + (f" ({len(n)} download(s) paused.)" if n else "")
        activity.log("Folder missing", "paused", "", msg)
        from . import watch
        watch.notify(cfg, "Scanarr: folder missing", msg, tags="warning")
    elif was and not lost:
        activity.log("Folder back", "resumed", "", "Collection and Temp are the real folders again - downloads and renaming continue.")
    return bool(lost)


# ---------------------------------------------------------------- main loop body
def make_clients(cfg):
    o = cfg.get("opensubtitles") or {}
    return (OpenSubtitles(o.get("api_key", ""), o.get("username", ""), o.get("password", "")),
            naming.TMDb(cfg.get("tmdb_api_key")))


def _mins(hhmm):
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def in_window(cfg, now=None):
    """True when renaming is allowed right now."""
    if cfg.get("rename_mode", "immediate") != "window":
        return True
    w = cfg.get("rename_window") or {}
    a, b = _mins(w.get("start")), _mins(w.get("end"))
    if a is None or b is None or a == b:
        return True
    t = now if now is not None else time.localtime()
    cur = t.tm_hour * 60 + t.tm_min
    return a <= cur < b if a < b else (cur >= a or cur < b)  # window may cross midnight


_housekeeping = {"day": None}


def housekeeping_due(cfg, now=None):
    t = now if now is not None else time.localtime()
    at = _mins(cfg.get("housekeeping_time"))
    if at is None:
        return False
    today = time.strftime("%Y-%m-%d", t)
    if _housekeeping["day"] == today or t.tm_hour * 60 + t.tm_min < at:
        return False
    return True


_tidy = {"day": None}


def tidy_history(cfg, now=None):
    """Once a day: delete Log entries (and old Renamed history, if you chose a limit). The database is in
    Config (SSD), so this never touches the HDD."""
    t = now if now is not None else time.localtime()
    today = time.strftime("%Y-%m-%d", t)
    if _tidy["day"] == today:
        return 0
    _tidy["day"] = today
    n = activity.prune(cfg.get("log_keep_days", 365), cfg.get("renames_keep_days", 0))
    if n:
        log.info("history: removed %d old entries", n)
    return n


def run_once(cfg, manual=False):
    """One cycle. The HDD is only touched when it must be:
    - a download finished (qBit has just woken the HDD to move it there), or
    - you pressed "Check now" / approved a review / pressed Undo, or
    - the daily housekeeping time, if you chose "daily" instead of "when the HDD is awake"."""
    with WORK_LOCK:
        return _run_once(cfg, manual)


def _run_once(cfg, manual):
    osub, tmdb = make_clients(cfg)
    done = 0
    _active["ok"] = False      # Unsorted waits until this cycle knows which files belong to torrents
    try:
        tidy_history(cfg)
    except Exception as e:
        log.warning("history cleanup: %s", e)
    try:
        from . import backups
        backups.daily(cfg)                       # SSD only: settings + history, once a day
    except Exception as e:
        log.warning("automatic backup: %s", e)
    try:
        qb = QBit.from_cfg(cfg["qbit"])
        try:
            try:
                from . import bootstrap
                bootstrap.run(cfg)               # stacks made by the setup wizard: wire everything up (retries until done)
            except Exception as e:
                log.warning("setup step will retry: %s", e)
            folders.attach(cfg, qb)              # qBit API
            rev = config.categories_rev(cfg)
            torrents = qb.list()                 # qBit API - fetched once, shared by every pass
            note_torrents(cfg, torrents)
            if folder_guard_pass(qb, cfg, torrents):
                return done                      # a folder isn't the real one: pause, move nothing
            try:
                disk_guard_pass(qb, cfg, torrents)
            except Exception as e:
                log.warning("disk guard: %s", e)
            removed = guard_pass(qb, cfg, rev, torrents)
            try:
                route_pass(qb, cfg, rev, torrents, removed)
            except Exception as e:
                log.warning("routing torrents added in qBittorrent: %s", e)
            dead_pass(qb, cfg, rev, torrents, removed)
            peek_cleanup(qb, torrents, removed)
            subs_search_pass(osub, cfg)          # internet + SSD
            if manual or in_window(cfg):
                done += completed_pass(qb, osub, tmdb, cfg, rev, torrents, removed)  # HDD only if something finished
            if unsorted_due() and not manual and in_window(cfg):   # dropped into Unsorted: HDD is awake now
                _events["unsorted_dirty"] = False
                done += unsorted_pass(osub, tmdb, cfg)
            mode = cfg.get("housekeeping", "awake")
            if manual or (mode != "off" and (done > 0 or _more["unsorted"])):
                done += awake_housekeeping(osub, tmdb, cfg)        # HDD is awake right now anyway (updates Files too)
            elif mode == "daily" and housekeeping_due(cfg):
                done += awake_housekeeping(osub, tmdb, cfg)
                _housekeeping["day"] = time.strftime("%Y-%m-%d")
            elif done > 0:
                refresh_index(cfg)                                 # housekeeping off: still keep Files current
        finally:
            qb.close()
    finally:
        osub.close()
    return done


def approve_review(rid, targets, cfg):
    """targets: list of destination paths relative to Completed (user-edited), one per item."""
    folderguard.guard()
    folders.attach(cfg)
    r = activity.get_review(rid)
    if not r or r["status"] != "pending":
        raise ValueError("review not found")
    completed = config.completed_dir(cfg)
    items = r["items"]
    if len(targets) != len(items):
        raise ValueError("wrong number of names")
    for it, rel in zip(items, targets):
        rel = rel.strip().lstrip("/\\")
        ext = os.path.splitext(it["src"])[1].lower()
        if not rel.lower().endswith(ext):
            rel += ext
        it["dst"] = os.path.normpath(os.path.join(completed, *re.split(r"[\\/]", rel)))
    osub, _ = make_clients(cfg)
    try:
        execute(items, r["label"], cfg, osub)
    finally:
        osub.close()
    activity.set_review_status(rid, "done")
    if r["hash"] and cfg.get("auto_remove", True):
        qb = QBit.from_cfg(cfg["qbit"])
        try:
            qb.delete(r["hash"], delete_files=True)
        except Exception as e:
            log.warning("couldn't remove torrent after review: %s", e)
        finally:
            qb.close()
