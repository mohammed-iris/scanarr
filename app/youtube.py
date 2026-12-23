"""YouTube (and the other sites yt-dlp knows) downloads: Movie, Video or Audio.

  search / probe  -> what a link or a search finds (title, channel, length; a playlist's videos)
  queue           -> one download at a time, a pause between them, slow retries: YouTube blocks IPs that hurry
  Temp/YouTube    -> where a download is made (SSD); then:
     Movie: into Unsorted with a note (title, year, language, link) -> Scanarr files it in Movies/<Language>/
     Video: Collection/YouTube/<channel or playlist>/Title [id].mkv
     Audio: Collection/Music/<artist>/<album>/Title.mp3 (one file per chapter if you like), tags written

yt-dlp lives in <Config>/tools/yt-dlp and updates itself once a day (the copy in the image is the fallback),
because image updates would otherwise undo it and YouTube changes often. ffmpeg and Deno (the JavaScript
runtime YouTube now needs) come with the image.
"""
import csv
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from . import activity, config, folderguard, folders, naming

log = logging.getLogger("scanarr.youtube")

MODES = ("movie", "video", "audio")
STATE = {"job": None, "proc": None, "paused": None, "updating": False, "version": None, "cancel": set()}
_wake = threading.Event()
_started = {"v": False}
MIN_MOVIE_SECONDS = 70 * 60
VIDEO_EXT = {".mkv", ".mp4", ".webm", ".mov", ".avi", ".m4v"}
AUDIO_EXT = {".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav", ".aac"}
YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})")


# ---------------------------------------------------------------- yt-dlp itself
def tools_dir():
    return os.path.join(config.CONFIG_DIR, "tools", "yt-dlp")


def _env():
    env = dict(os.environ)
    t = tools_dir()
    if os.path.isdir(os.path.join(t, "yt_dlp")):
        env["PYTHONPATH"] = t + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("HOME", "/tmp")
    return env


def cookies_file():
    return os.path.join(config.CONFIG_DIR, "youtube-cookies.txt")


def _cmd(args):
    extra = ["--cookies", cookies_file()] if os.path.isfile(cookies_file()) else []
    return [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-colors", *extra, *args]


def run(args, timeout=120):
    return subprocess.run(_cmd(args), env=_env(), capture_output=True, text=True, timeout=timeout)


def version():
    try:
        r = run(["--version"], timeout=30)
        v = r.stdout.strip().splitlines()[-1] if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.TimeoutExpired, IndexError):
        v = None
    STATE["version"] = v
    return v


def update(force=False):
    """Install the newest yt-dlp (with its YouTube helper, yt-dlp-ejs) into Config, at most once a day."""
    last = float(activity.kv_get("ytdlp_updated") or 0)
    if not force and time.time() - last < 86400:
        return None
    if STATE["updating"]:
        return None
    STATE["updating"] = True
    t = tools_dir()
    new = t + ".new"
    try:
        shutil.rmtree(new, ignore_errors=True)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "--no-cache-dir", "--quiet",
                            "--disable-pip-version-check", "--target", new, "yt-dlp[default]"],
                           capture_output=True, text=True, timeout=600, env={**os.environ, "HOME": "/tmp"})
        if r.returncode != 0 or not os.path.isdir(os.path.join(new, "yt_dlp")):
            raise RuntimeError((r.stderr or r.stdout or "pip failed").strip().splitlines()[-1][:200])
        shutil.rmtree(t, ignore_errors=True)
        os.makedirs(os.path.dirname(t), exist_ok=True)
        os.replace(new, t)
        activity.kv_set("ytdlp_updated", time.time())
        v = version()
        log.info("yt-dlp updated to %s", v)
        return v
    except Exception as e:
        activity.kv_set("ytdlp_updated", time.time() - 86400 + 3600)   # try again in an hour, not every loop
        log.warning("yt-dlp update failed: %s", e)
        return None
    finally:
        shutil.rmtree(new, ignore_errors=True)
        STATE["updating"] = False


# ---------------------------------------------------------------- what a link or a search finds
def video_id(url):
    m = YT_ID.search(url or "")
    return m.group(1) if m else None


def is_link(s):
    return bool(re.match(r"^https?://\S+$", (s or "").strip(), re.I))


_JUNK_WORDS = re.compile(
    r"\b(full\s*movie|full\s*length|movie|film|hd|fhd|uhd|4k|1080p|720p|480p|remastered|restored|official|"
    r"new|latest|super\s*hit|blockbuster|high\s*quality|hq|best\s*quality|with\s*english\s*subtitles?|english\s*subtitles?|eng\s*subs?|"
    r"subtitles?|dubbed|exclusive|watch\s*online|free)\b", re.I)


_CLICKBAIT = re.compile(
    r"\b(this|these|will|make|makes|you|your|he|she|they|his|her|hunts?|must|watch|best|top|new|latest|released|"
    r"superhit|super\s*hit|blockbuster|dubbed|south\s*indian|hollywood|bollywood|action\s+movie|thriller\s+movie|"
    r"secret|agent|uncovers?|without|mercy|gang|killers?)\b", re.I)
_CAPS_RUN = re.compile(r"(?<![\w'])[A-Z][A-Z0-9'&:.\-]*(?:\s+[A-Z0-9][A-Z0-9'&:.\-]*)*(?![\w'])")


def _tidy_title(x, language=None):
    x = re.sub(r"[\[(]?\b(19[2-9]\d|20[0-4]\d)\b[\])]?", " ", x)
    if language:
        x = re.sub(rf"\b{re.escape(language)}\b", " ", x, flags=re.I)
    x = _JUNK_WORDS.sub(" ", x)
    x = re.sub(r"[\[\]()#|:!?]+", " ", x)
    x = re.sub(r"\s+", " ", x).strip(" -.,&'")
    return x


def guess_movie(title):
    """The film's name from a YouTube title, e.g. 'Yavanika (1982) | Malayalam Full Movie | Mammootty' -> Yavanika,
    1982, Malayalam; 'Liam Neeson In DEADLY SHADOWS | A Secret Agent...' -> Deadly Shadows. sure=False when the
    title is mostly clickbait: the box is then left empty for you to fill in rather than guessed wrong."""
    t = naming.fix_mojibake(title or "")
    t = re.sub(r"[^\w\s|()\[\]:'&,.!?\-\u2022\u2013\u2014]", " ", t)          # emoji and symbols
    t = re.sub(r"\b(with\s+)?(english|eng|malayalam|tamil|hindi|arabic)\s*(sub(title)?s?|subbed|cc)\b", " ", t, flags=re.I)
    language = naming.language_from_release(t)
    named = language
    if re.search(r"\bdub(bed)?\b", t, re.I):
        language = None                              # 'Dubbed in Hindi': that's not the film's original language
    ym = re.search(r"\b(19[2-9]\d|20[0-4]\d)\b", t)
    year = int(ym.group(1)) if ym else None
    segments = [x for x in re.split(r"\s*[|\u2022\u2013\u2014]\s*|\s-\s", t) if x.strip()]
    cand, sure = None, False
    for run in _CAPS_RUN.findall(t):                     # 'DEADLY SHADOWS', 'THE PUNISHMENT:', 'THORNFALL'
        c = _tidy_title(run, named)
        letters = re.sub(r"[^A-Za-z]", "", c)
        if len(letters) >= 4 and not re.fullmatch(r"(?i)(hd|fhd|uhd|hq|4k|full|movie|new|official|english|hindi)+", letters):
            cand, sure = c.title() if c.isupper() else c, True
            break
    if not cand and ym:                                  # 'Yavanika (1982) | ...': what's before the year
        seg = next((x for x in segments if ym.group(1) in x), "")
        c = _tidy_title(seg[:seg.find(ym.group(1))], named)
        if c and not _CLICKBAIT.search(c):
            cand, sure = c, True
    if not cand and segments:
        c = _tidy_title(segments[0], named)
        if c:
            cand = c
            sure = not _CLICKBAIT.search(t) and len(c.split()) <= 5
    return {"title": cand or "", "year": year, "language": language, "sure": bool(cand and sure)}


def _entry(e):
    url = e.get("webpage_url") or e.get("url") or ""
    if url and not url.startswith("http") and e.get("id"):
        url = f"https://www.youtube.com/watch?v={e['id']}"
    return {"id": e.get("id"), "url": url, "title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
            "duration": e.get("duration"), "views": e.get("view_count"), "uploaded": e.get("upload_date"),
            "live": bool(e.get("is_live") or e.get("live_status") in ("is_live", "is_upcoming"))}


def probe(url, timeout=90):
    """A video or a playlist, without downloading. Playlists list their videos (titles, lengths)."""
    r = run(["-J", "--flat-playlist", "--no-warnings", "--skip-download", url], timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(_why(r.stderr) or "yt-dlp couldn't read that link")
    d = json.loads(r.stdout)
    if d.get("_type") == "playlist" or d.get("entries"):
        entries = [_entry(e) for e in d.get("entries") or [] if e]
        done = activity.yt_active_ids() | archived_ids()
        for e in entries:
            e["have"] = bool(e["id"] and e["id"] in done)
        return {"kind": "playlist", "title": d.get("title") or "", "channel": d.get("channel") or d.get("uploader") or "",
                "url": url, "entries": entries}
    e = _entry(d)
    e.update(kind="video", guess=guess_movie(e["title"]), have=bool(e["id"] and e["id"] in (activity.yt_active_ids() | archived_ids())),
             description=(d.get("description") or "")[:400])
    return e


def search(q, n=20):
    r = run(["-J", "--flat-playlist", "--no-warnings", f"ytsearch{max(1, min(int(n), 50))}:{q}"], timeout=90)
    if r.returncode != 0:
        raise RuntimeError(_why(r.stderr) or "YouTube search failed")
    d = json.loads(r.stdout)
    done = activity.yt_active_ids() | archived_ids()
    out = []
    for e in d.get("entries") or []:
        if not e:
            continue
        x = _entry(e)
        x["have"] = bool(x["id"] and x["id"] in done)
        x["guess"] = guess_movie(x["title"])
        out.append(x)
    return out


def _why(stderr):
    """The useful line of a yt-dlp error, in plain words where we know it."""
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    err = next((ln for ln in reversed(lines) if ln.startswith("ERROR")), lines[-1] if lines else "")
    low = err.lower()
    if "not a bot" in low or "sign in to confirm" in low:
        return ("YouTube wants a sign-in to prove this isn't a bot. Scanarr retries later; if it keeps happening, "
                "add your YouTube cookies in Settings -> YouTube.")
    if "private video" in low:
        return "This video is private."
    if "video unavailable" in low or "has been removed" in low:
        return "This video is no longer available."
    if "age" in low and "sign in" in low:
        return "This video is age-restricted and needs a signed-in YouTube account."
    return re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?", "", err)[:240]


def archived_ids():
    """Video ids yt-dlp has downloaded before (its archive file): never downloaded twice."""
    out = set()
    try:
        with open(archive_file(), encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2:
                    out.add(parts[1])
    except OSError:
        pass
    return out


def unarchive(vid):
    """Forget one id: it was downloaded but couldn't be filed, so the retry has to download it again."""
    try:
        with open(archive_file(), encoding="utf-8") as f:
            lines = f.readlines()
        keep = [x for x in lines if x.split()[-1:] != [vid]]
        if len(keep) != len(lines):
            tmp = archive_file() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(keep)
            os.replace(tmp, archive_file())
    except OSError:
        pass


def archive_file():
    return os.path.join(config.CONFIG_DIR, "youtube-archive.txt")


# ---------------------------------------------------------------- CSV import
_COLS = {
    "url": ("youtube link", "youtube url", "link", "url", "youtube", "video"),
    "title": ("title", "name", "movie", "film"),
    "year": ("year",),
    "language": ("language", "lang"),
    "mode": ("mode", "type", "save as", "as"),
    "quality": ("quality", "resolution"),
    "artist": ("artist", "singer"),
    "album": ("album",),
}


def _col(header):
    h = re.sub(r"\(.*?\)", "", (header or "").strip().lower()).strip()
    for key, names in _COLS.items():
        if h in names:
            return key
    for key, names in _COLS.items():
        if any(h.startswith(n) for n in names if len(n) > 3):
            return key
    return None


def parse_csv(text, default_mode="movie"):
    """Rows of a CSV (or rows pasted from a sheet, tab-separated) -> items with a status each:
    ready / in library / already downloaded / duplicate / bad link / no title."""
    text = (text or "").lstrip("﻿")
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel_tab if "\t" in text.split("\n", 1)[0] else csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if not rows:
        return []
    cols = [_col(h) for h in rows[0]]
    if "url" not in cols:                      # no header row: find the link column by its contents
        cols = [None] * len(rows[0])
        for i, c in enumerate(rows[0]):
            if is_link(c):
                cols[i] = "url"
        if "title" not in cols and len(rows[0]) > 1:
            cols[next(i for i, c in enumerate(cols) if c is None)] = "title"
        body = rows
    else:
        body = rows[1:]
    cfg = config.load()
    try:
        folders.attach(cfg)
    except Exception:
        cfg = None
    done, seen, out = archived_ids() | activity.yt_active_ids(), set(), []
    for n, r in enumerate(body, start=2 if body is not rows else 1):
        item = {"row": n}
        for i, key in enumerate(cols):
            if key and i < len(r) and r[i].strip() and key not in item:
                item[key] = r[i].strip()
        url = item.get("url", "")
        mode = (item.get("mode") or default_mode).lower()
        item["mode"] = mode if mode in MODES else default_mode
        y = re.search(r"\d{4}", item.get("year", ""))
        item["year"] = int(y.group(0)) if y else None
        item["video_id"] = video_id(url)
        key = item["video_id"] or url
        if not is_link(url):
            item["status"] = "bad link"
        elif item["mode"] == "movie" and not item.get("title"):
            item["status"] = "no title"
        elif key in seen:
            item["status"] = "duplicate"
        elif item["video_id"] and item["video_id"] in done:
            item["status"] = "already downloaded"
        elif item["mode"] == "movie" and cfg and _in_library(cfg, item):
            item["status"] = "in library"
        else:
            item["status"] = "ready"
        seen.add(key)
        out.append(item)
    return out


def _in_library(cfg, item):
    name = naming.movie_name(item.get("title"), item.get("year"))
    root = config.kind_dir(cfg, "movies")
    return bool(activity.library_find(os.path.join(root, name), root=root))


# ---------------------------------------------------------------- the queue
def add(items):
    """items: [{url, mode, title?, year?, language?, quality?, artist?, album?, folder?}] -> job ids."""
    ids = []
    for it in items:
        url = (it.get("url") or "").strip()
        if not is_link(url):
            continue
        mode = it.get("mode") if it.get("mode") in MODES else "movie"
        opts = {k: it[k] for k in ("title", "year", "language", "quality", "artist", "album", "folder", "channel",
                                   "playlist", "split_chapters") if it.get(k) not in (None, "")}
        ids.append(activity.yt_add(url, mode, opts, title=it.get("title") or it.get("label") or url,
                                   video_id=video_id(url) or it.get("id")))
    if ids:
        _wake.set()
    return ids


def cancel(jid):
    j = activity.yt_get(jid)
    if not j:
        return False
    if j["status"] == "downloading":
        STATE["cancel"].add(jid)
        p = STATE.get("proc")
        if p and STATE.get("job") == jid:
            try:
                p.terminate()
            except OSError:
                pass
    elif j["status"] == "queued":
        activity.yt_update(jid, status="cancelled", error="cancelled")
    return True


def retry(jid):
    j = activity.yt_get(jid)
    if j and j["status"] in ("failed", "cancelled", "skipped"):
        activity.yt_update(jid, status="queued", attempts=0, next_try=0, error=None, progress=0)
        _wake.set()
        return True
    return False


def status():
    jobs = activity.yt_list(500)
    counts = {}
    for j in jobs:
        counts[j["status"]] = counts.get(j["status"], 0) + 1
    return {"version": STATE["version"], "updating": STATE["updating"], "paused": STATE["paused"],
            "job": STATE["job"], "counts": counts, "updated": float(activity.kv_get("ytdlp_updated") or 0) or None,
            "available": STATE["version"] is not None}


# ---------------------------------------------------------------- one download
def _quality_fmt(q):
    q = str(q or "1080").lower()
    if q in ("best", "max", "4k") or not q.isdigit():
        return "bv*+ba/b"
    return f"bv*[height<={q}]+ba/b[height<={q}]/bv*+ba/b"


def build_args(job, cfg, workdir):
    y = {**config.DEFAULTS["youtube"], **(cfg.get("youtube") or {})}
    o = job["opts"]
    args = ["--newline", "--progress", "--no-playlist", "--no-mtime", "--embed-metadata",
            "--progress-template", "download:SCANARR|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
            "--print", "after_move:SCANARRFILE|%(filepath)s",
            "--print", "before_dl:SCANARRINFO|%(.{id,title,channel,uploader,upload_date,duration,playlist_title})j",
            "--download-archive", archive_file(),
            "--retries", "5", "--fragment-retries", "10", "--retry-sleep", "exp=5:120",
            "--sleep-requests", "1", "--sleep-interval", "3", "--max-sleep-interval", "8",
            "-o", os.path.join(workdir, "%(title).150B [%(id)s].%(ext)s")]
    if int(y.get("rate_limit_kbps") or 0) > 0:
        args += ["--limit-rate", f"{int(y['rate_limit_kbps'])}K"]
    if job["mode"] == "audio":
        fmt = o.get("format") or y.get("audio_format") or "mp3"
        args += ["-f", "ba/b", "-x", "--audio-format", fmt, "--audio-quality", "0"]
        if o.get("split_chapters", y.get("split_chapters", True)):
            args += ["--split-chapters", "-o", "chapter:" + os.path.join(workdir, "chapters", "%(section_number)03d - %(section_title).120B.%(ext)s")]
    else:
        args += ["-f", _quality_fmt(o.get("quality") or y.get("quality")),
                 "--merge-output-format", "mp4" if (y.get("container") == "mp4") else "mkv"]
        langs = [lang for lang in (cfg.get("subtitle_languages") or ["en"]) if lang]
        if y.get("subtitles", True) and langs:
            args += ["--write-subs", "--sub-langs", ",".join(f"{lang}.*,{lang}" for lang in langs), "--convert-subs", "srt"]
            if y.get("auto_captions"):
                args += ["--write-auto-subs"]
    args.append(job["url"])
    return args


def _safe_move(src, dst):
    """Move across disks without a half-copied file ever looking finished (Unsorted waits for real files)."""
    base, ext = os.path.splitext(dst)
    n = 2
    while os.path.exists(dst):
        dst = f"{base} ({n}){ext}"
        n += 1
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + ".scanarr-part"
    shutil.copyfile(src, part)
    os.replace(part, dst)
    os.remove(src)
    return dst


def _sub_lang(path):
    m = re.search(r"\.([A-Za-z]{2,3})(?:[-_][A-Za-z0-9]+)?\.srt$", path)
    return m.group(1).lower() if m else None


def _tag_audio(path, tags):
    """Write title/artist/album/track into an audio file (ffmpeg, stream copy: small files, quick)."""
    tmp = path + ".tag" + os.path.splitext(path)[1]
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", path, "-map", "0", "-c", "copy"]
    for k, v in tags.items():
        if v not in (None, ""):
            cmd += ["-metadata", f"{k}={v}"]
    try:
        r = subprocess.run(cmd + [tmp], capture_output=True, text=True, timeout=300)
        if r.returncode == 0 and os.path.getsize(tmp) > 0:
            os.replace(tmp, path)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("couldn't tag %s: %s", path, e)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _video_nfo(info, url):
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', naming.NFO_MARK, "<movie>",
             f"  <title>{naming._x(info.get('title'))}</title>"]
    if info.get("channel"):
        lines.append(f"  <studio>{naming._x(info['channel'])}</studio>")
    d = info.get("upload_date") or ""
    if re.fullmatch(r"\d{8}", d):
        lines.append(f"  <premiered>{d[:4]}-{d[4:6]}-{d[6:]}</premiered>")
        lines.append(f"  <year>{d[:4]}</year>")
    lines += [f"  <source>{naming._x(url)}</source>", "</movie>"]
    return "\n".join(lines) + "\n"


def finish(job, cfg, workdir, printed, info):
    """Put a finished download where it belongs. Returns the main destination path."""
    o, mode = job["opts"], job["mode"]
    files = [p for p in printed if os.path.isfile(p)]
    allf = [os.path.join(dp, n) for dp, _d, ns in os.walk(workdir) for n in ns if not n.endswith((".part", ".ytdl"))]
    subs = [p for p in allf if p.lower().endswith(".srt")]
    title = info.get("title") or job.get("title") or "video"
    channel = o.get("channel") or info.get("channel") or info.get("uploader") or "YouTube"
    if mode == "audio":
        chapters = sorted(p for p in allf if os.sep + "chapters" + os.sep in p and os.path.splitext(p)[1].lower() in AUDIO_EXT)
        tracks = chapters or [p for p in (files or allf) if os.path.splitext(p)[1].lower() in AUDIO_EXT]
        if not tracks:
            raise RuntimeError("no audio file was made")
        artist = o.get("artist") or channel
        album = o.get("album") or (o.get("playlist") if o.get("playlist") else title)
        dst_dir = os.path.join(config.kind_dir(cfg, "music"), naming.clean(artist), naming.clean(album))
        out = []
        for n, t in enumerate(tracks, start=1):
            name = os.path.splitext(os.path.basename(t))[0]
            ttitle = re.sub(r"^\d{3} - ", "", name) if chapters else (o.get("title") or title)
            _tag_audio(t, {"title": ttitle, "artist": artist, "album": album, "album_artist": artist,
                           "track": n if chapters else None})
            fname = (f"{n:02d} - {naming.clean(ttitle)}" if chapters else naming.clean(ttitle)) + os.path.splitext(t)[1].lower()
            out.append(_safe_move(t, os.path.join(dst_dir, fname)))
        return out[0]
    vids = [p for p in (files or allf) if os.path.splitext(p)[1].lower() in VIDEO_EXT]
    if not vids:
        raise RuntimeError("no video file was made")
    main = max(vids, key=os.path.getsize)
    ext = os.path.splitext(main)[1].lower()
    if mode == "movie":
        mt = o.get("title") or guess_movie(title)["title"]
        year = o.get("year")
        stem = naming.movie_name(mt, year) if year else naming.clean(mt)
        root = config.kind_dir(cfg, "unsorted")
        os.makedirs(root, exist_ok=True)
        dst = os.path.join(root, stem + ext)
        n = 2
        while os.path.exists(dst):
            dst = os.path.join(root, f"{stem} ({n}){ext}")
            n += 1
        dst_stem = os.path.splitext(dst)[0]
        for s in subs:                          # subtitles first, named for the video: Unsorted keeps them
            lang = _sub_lang(s)
            if lang:
                _safe_move(s, f"{dst_stem}.{lang}.srt")
        note = {"kind": "movies", "title": mt, "year": year, "language": o.get("language") or guess_movie(title)["language"],
                "source": job["url"], "youtube_id": info.get("id") or job.get("video_id"), "channel": channel}
        with open(dst + ".scanarr.json", "w", encoding="utf-8") as f:   # the note goes before the video
            json.dump({k: v for k, v in note.items() if v not in (None, "")}, f)
        return _safe_move(main, dst)
    # Video
    folder = (o.get("playlist") if (cfg.get("youtube") or {}).get("folder_by") == "playlist" and o.get("playlist") else None) or \
        o.get("folder") or channel
    vid = info.get("id") or job.get("video_id")
    stem = naming.clean(o.get("title") or title) + (f" [{vid}]" if vid else "")
    dst = _safe_move(main, os.path.join(config.kind_dir(cfg, "youtube"), naming.clean(folder), stem + ext))
    dst_stem = os.path.splitext(dst)[0]
    for s in subs:
        lang = _sub_lang(s)
        if lang:
            _safe_move(s, f"{dst_stem}.{lang}.srt")
    if cfg.get("write_nfo", True):
        try:
            with open(dst_stem + ".nfo", "w", encoding="utf-8") as f:
                f.write(_video_nfo({**info, "title": o.get("title") or title, "channel": channel}, job["url"]))
        except OSError:
            pass
    return dst


def _run(job, cfg):
    jid = job["id"]
    tdir = config.temp_dir(cfg, "youtube")
    workdir = os.path.join(tdir, f"job-{jid}")
    shutil.rmtree(workdir, ignore_errors=True)
    os.makedirs(workdir, exist_ok=True)
    activity.yt_update(jid, status="downloading", progress=0, error=None)
    STATE.update(job=jid)
    printed, info, err_lines = [], {}, []
    last = 0
    try:
        p = subprocess.Popen(_cmd(build_args(job, cfg, workdir)), env=_env(), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, bufsize=1)
        STATE["proc"] = p
        for line in p.stdout:
            line = line.rstrip()
            if line.startswith("SCANARR|"):
                _, pct, speed, eta = (line.split("|") + ["", "", ""])[:4]
                if time.time() - last > 2:
                    try:
                        prog = float(pct.strip().rstrip("%")) / 100
                    except ValueError:
                        prog = None
                    activity.yt_update(jid, progress=prog if prog is not None else 0, speed=speed.strip(), eta=eta.strip())
                    last = time.time()
            elif line.startswith("SCANARRFILE|"):
                printed.append(line.split("|", 1)[1])
            elif line.startswith("SCANARRINFO|"):
                try:
                    info = json.loads(line.split("|", 1)[1])
                    if info.get("title"):
                        activity.yt_update(jid, title=info["title"])
                except ValueError:
                    pass
            else:
                err_lines.append(line)
                err_lines[:] = err_lines[-40:]
        rc = p.wait()
        if jid in STATE["cancel"]:
            STATE["cancel"].discard(jid)
            activity.yt_update(jid, status="cancelled", error="cancelled", speed=None, eta=None)
            return
        joined = "\n".join(err_lines)
        made = any(not n.endswith((".part", ".ytdl")) for _d, _s, ns in os.walk(workdir) for n in ns)
        if rc == 0 and not printed and not made:          # --print keeps yt-dlp quiet, so check the archive
            vid = job.get("video_id") or info.get("id")
            why = "already downloaded before" if (vid and vid in archived_ids()) else "nothing to download (live or upcoming?)"
            activity.yt_update(jid, status="skipped", progress=1, error=why, speed=None, eta=None)
            return
        if rc != 0:
            raise RuntimeError(_why(joined) or f"yt-dlp stopped (code {rc})")
        try:
            dst = finish(job, cfg, workdir, printed, info)
        except Exception:
            unarchive(info.get("id") or job.get("video_id"))
            raise
        activity.yt_update(jid, status="done", progress=1, dst=dst, speed=None, eta=None, error=None)
        label = info.get("title") or job.get("title") or job["url"]
        activity.log(label, "downloaded", dst, f"YouTube ({job['mode']})")
        if job["mode"] == "movie":
            from . import processor
            processor._events["unsorted_dirty"] = True      # Scanarr files it from Unsorted on its next round
    except Exception as e:
        n = (job.get("attempts") or 0) + 1
        y = cfg.get("youtube") or {}
        msg = str(e)[:240]
        final = n >= int(y.get("retries") or 3) or any(w in msg for w in ("private", "no longer available", "age-restricted"))
        activity.yt_update(jid, status="failed" if final else "queued", attempts=n, error=msg, speed=None, eta=None,
                           next_try=time.time() + 3600 * (2 ** (n - 1)))
        if final:
            activity.log(job.get("title") or job["url"], "error", "", f"YouTube: {msg}")
        log.warning("YouTube download %s failed (try %d): %s", jid, n, msg)
    finally:
        STATE.update(job=None, proc=None)
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------- the worker
def _blocked(cfg):
    """Why the next download must wait (None = go)."""
    if folderguard.lost():
        return "a folder is missing (disk not mounted)"
    t = (cfg.get("folders") or {}).get("temp")
    gb = float(cfg.get("disk_guard_gb") or 0)
    if t and gb > 0:
        try:
            if shutil.disk_usage(t).free < gb * 1024 ** 3:
                return f"less than {gb:g} GB free in Temp"
        except OSError:
            pass
    return None


def _loop():
    activity.yt_reset_stuck()
    version()
    while True:
        try:
            cfg = config.load()
            if (cfg.get("youtube") or {}).get("auto_update", True):
                update()
            job = activity.yt_next()
            if not job:
                STATE["paused"] = None
                _wake.wait(30)
                _wake.clear()
                continue
            try:
                folders.attach(cfg)
            except Exception:
                STATE["paused"] = "waiting for qBittorrent (it tells Scanarr where Temp and Collection are)"
                time.sleep(60)
                continue
            why = _blocked(cfg)
            if why:
                STATE["paused"] = why
                time.sleep(60)
                continue
            STATE["paused"] = None
            _run(job, cfg)
            pause = int((cfg.get("youtube") or {}).get("pause_seconds") or 0)
            if pause and activity.yt_next():
                STATE["paused"] = f"pausing {pause} s between downloads (keeps YouTube from blocking you)"
                time.sleep(pause)      # always the full pause: adding more doesn't hurry it
            _wake.clear()
        except Exception:
            log.exception("YouTube worker")
            time.sleep(30)


def start_worker():
    if _started["v"] or os.environ.get("PYTEST_CURRENT_TEST"):
        return
    _started["v"] = True
    threading.Thread(target=_loop, daemon=True, name="youtube").start()
