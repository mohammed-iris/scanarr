"""Re-organize the library: give files already in Movies/ and TV/ the same clean names new downloads get
(e.g. add episode titles to older episodes, fix files copied in by hand).

Two steps, both started by you (it reads the whole Movies/TV folders, so it never runs on its own):
  1. preview - works out the new names, touches nothing
  2. apply   - renames what the preview listed; each rename shows up in "Renamed" with Undo
Files Scanarr isn't sure about are skipped and left exactly where they are (they don't go to Needs review).
"""
import logging
import os
import re
import shutil
import threading
import time

from . import activity, config, folders, memory, naming, processor

log = logging.getLogger("scanarr.reorganize")

SUB_RE = re.compile(r"^\.([a-z]{2,3})\.srt$", re.I)   # "<stem>.en.srt": the subtitle names Scanarr writes
MAX_LIST = 2000                                          # changes kept for the preview/apply list

JOB = {"state": "idle", "phase": None, "done": 0, "total": 0, "item": "", "changes": [], "skipped": [],
       "unchanged": 0, "applied": 0, "failed": [], "ts": None, "error": None}
_lock = threading.Lock()


def _reset(phase):
    JOB.update(state="running", phase=phase, done=0, total=0, item="", error=None, ts=time.time())
    if phase == "preview":
        JOB.update(changes=[], skipped=[], unchanged=0, applied=0, failed=[])
    else:
        JOB.update(applied=0, failed=[])


def _videos(root):
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for n in sorted(files):
            p = os.path.join(d, n)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if processor.is_video(n, size):
                yield p, size


def _label(path, root, kind):
    """What to read the name from. TV: the show folder helps with bare names like 'S01E01.mkv'."""
    stem = os.path.splitext(os.path.basename(path))[0]
    if kind == "tv":
        rel = os.path.relpath(path, root).replace(os.sep, "/").split("/")
        if len(rel) > 2 and naming.is_language_folder(rel[0]):
            rel = rel[1:]                                 # TV/<Language>/Show/...: the show is one level down
        if len(rel) > 1:
            return f"{rel[0]} {stem}"
    return stem


def plan_one(path, size, root, kind, cfg, tmdb, extra=None):
    """Returns ("same", None) / ("skip", reason) / ("move", target). extra gets the .nfo details."""
    label = _label(path, root, kind)
    top = os.path.relpath(path, root).replace(os.sep, "/").split("/")[0]
    rule = memory.rule(naming.studio_key(top)) or memory.rule(naming.studio_key(os.path.basename(path)))
    if (rule and rule.get("kind") == "xxx") or naming.looks_nsfw(top) or naming.looks_nsfw(os.path.basename(path)):
        try:
            items = processor.plan_extras(top if naming.looks_nsfw(top) or rule else os.path.splitext(os.path.basename(path))[0],
                                          [{"name": os.path.basename(path), "size": size}], cfg)
        except processor.NeedsReview as e:
            return "skip", str(e.args[0])
        if extra is not None:
            extra["why"] = "Extras in " + ("TV" if kind == "tv" else "Movies")
            extra["nsfw"] = True
        dst = items[0]["dst"]
        return ("skip", f"{os.path.basename(dst)} already exists") if os.path.exists(dst) else ("move", dst)
    try:
        rel = os.path.relpath(path, root).replace(os.sep, "/").split("/")
        hint = rel[0] if len(rel) > 1 and naming.is_language_folder(rel[0]) else None     # Movies/Malayalam/...
        items = processor.plan_videos(label, [{"name": os.path.basename(path), "size": size}],
                                      "movies" if kind == "movies" else "tv", cfg, tmdb, keep_show_dir=False,
                                      lang_hint=hint)
    except processor.NeedsReview as e:
        return "skip", str(e.args[0]) if e.args else "not sure about the name"
    if not items:
        return "skip", "no video found"
    dst = items[0]["dst"]
    if extra is not None:
        extra.update({k: items[0][k] for k in ("nfo", "tvnfo") if items[0].get(k)})
    if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(path)):
        return "same", None
    if os.path.exists(dst):
        return "skip", f"{os.path.basename(dst)} already exists"
    return "move", dst


def preview(cfg):
    """Work out every change (TMDb lookups are cached, so a second preview is quick)."""
    osub, tmdb = processor.make_clients(cfg)
    osub.close()
    found = []
    for kind in ("movies", "tv"):
        root = config.kind_dir(cfg, kind)
        if os.path.isdir(root):
            found += [(p, s, root, kind) for p, s in _videos(root)]
    JOB["total"] = len(found)
    targets = set()
    for i, (p, size, root, kind) in enumerate(found):
        JOB.update(done=i, item=os.path.basename(p))
        extra = {}
        try:
            what, val = plan_one(p, size, root, kind, cfg, tmdb, extra)
        except Exception as e:        # e.g. TMDb down: skip this one, carry on
            what, val = "skip", f"error: {str(e)[:80]}"
        if what == "move" and os.path.normcase(val) in targets:
            what, val = "skip", f"another file would also become {os.path.basename(val)}"
        rel = os.path.relpath(p, config.completed_dir(cfg))
        if what == "same":
            JOB["unchanged"] += 1
        elif what == "skip":
            if len(JOB["skipped"]) < MAX_LIST:
                JOB["skipped"].append({"path": rel, "why": val})
        else:
            targets.add(os.path.normcase(val))
            if not extra.get("why"):
                a, b = os.path.dirname(rel).replace(os.sep, "/"), os.path.dirname(os.path.relpath(val, config.completed_dir(cfg))).replace(os.sep, "/")
                extra["why"] = "Language folder" if a != b and os.path.basename(p) == os.path.basename(val) else "Better name"
            if len(JOB["changes"]) < MAX_LIST:
                JOB["changes"].append({"src": p, "dst": val, "from": rel, **extra,
                                       "to": os.path.relpath(val, config.completed_dir(cfg))})
    JOB["done"] = len(found)


def _subs_of(src):
    """Scanarr-style subtitles next to a video: '<stem>.<lang>.srt'."""
    d, stem = os.path.dirname(src), os.path.splitext(os.path.basename(src))[0]
    out = []
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in names:
        if n.startswith(stem) and SUB_RE.match(n[len(stem):]):
            out.append((os.path.join(d, n), SUB_RE.match(n[len(stem):]).group(1).lower()))
    return out


def move_one(src, dst, cfg, change=None):
    """Rename one video (and its subtitles). Same checks as every other rename: stays inside Completed,
    never overwrites, recorded in Renamed so it can be undone."""
    completed = config.completed_dir(cfg)
    if not os.path.isfile(src):
        raise ValueError("file is gone")
    if not processor._under(dst, completed):
        raise ValueError("target outside the Completed folder")
    if os.path.exists(dst):
        raise ValueError("target already exists")
    subs = _subs_of(src)
    stem_dst = os.path.splitext(dst)[0]
    for _, lang in subs:
        if os.path.exists(f"{stem_dst}.{lang}.srt"):
            raise ValueError(f"subtitle {os.path.basename(stem_dst)}.{lang}.srt already exists")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(src, dst)
    nfo_src, nfo_dst = os.path.splitext(src)[0] + ".nfo", stem_dst + ".nfo"
    if (change or {}).get("nsfw"):
        for n in os.listdir(os.path.dirname(src)) if os.path.isdir(os.path.dirname(src)) else []:
            if n.lower().endswith(".nfo"):          # no .nfo for Extras: Jellyfin must not pick it up
                try:
                    os.remove(os.path.join(os.path.dirname(src), n))
                except OSError:
                    pass
    elif os.path.exists(nfo_src) and naming.is_scanarr_nfo(nfo_src) and not os.path.exists(nfo_dst):
        try:
            os.remove(nfo_src)       # rewritten below for the new name and place
        except OSError:
            pass
    if not (change or {}).get("nsfw"):
        processor.write_nfo({"dst": dst, **{k: (change or {}).get(k) for k in ("nfo", "tvnfo")}})
    moved = []
    for s, lang in subs:
        sdst = f"{stem_dst}.{lang}.srt"
        try:
            shutil.move(s, sdst)
            moved.append(sdst)
        except OSError as e:
            log.warning("subtitle not moved: %s (%s)", s, e)
    label = os.path.basename(src)
    activity.add_rename(label, src, dst, moved)
    activity.move_subs_queue(src, dst)
    activity.library_remove(src)
    activity.library_add(dst)
    activity.log(label, "renamed", dst, "re-organize library")
    stop = None
    for kind in ("movies", "tv"):
        root = config.kind_dir(cfg, kind)
        if processor._under(src, root):
            stop = root
    processor._cleanup_empty(os.path.dirname(src), stop_at=stop)


def dismiss(index):
    """A suggested fix you took another way (sent back to Unsorted to edit): it stays in the list so the other
    fixes keep their numbers, but it isn't shown or applied."""
    if 0 <= index < len(JOB["changes"]):
        JOB["changes"][index]["dismissed"] = True
        return JOB["changes"][index]
    return None


def apply(cfg):
    todo = [c for c in JOB["changes"] if not c.get("dismissed")]
    JOB["total"] = len(todo)
    with processor.WORK_LOCK:     # the download worker waits while files are being moved
        for i, c in enumerate(todo):
            JOB.update(done=i, item=os.path.basename(c["src"]))
            try:
                move_one(c["src"], c["dst"], cfg, c)
                JOB["applied"] += 1
            except Exception as e:
                JOB["failed"].append({"path": c["from"], "why": str(e)[:120]})
    JOB.update(done=len(todo), changes=[])
    if JOB["applied"]:
        processor.refresh_index(cfg)


def start(phase, cfg, selected=None):
    """Run preview or apply in the background. Returns False if a job is already running.
    selected: for apply, the positions (in the preview's list) of the changes you ticked; None = all."""
    if not cfg.get("folders"):
        folders.attach(cfg)    # the web page sends settings without folders: fill them in (raises if qBit is down)
    if not _lock.acquire(blocking=False):
        return False
    if phase == "apply" and not JOB["changes"]:
        _lock.release()
        raise ValueError("Nothing to apply - run a preview first.")
    if phase == "apply" and selected is not None:
        keep = {int(i) for i in selected if str(i).lstrip("-").isdigit()}
        JOB["changes"] = [c for i, c in enumerate(JOB["changes"]) if i in keep]
        if not JOB["changes"]:
            _lock.release()
            raise ValueError("Nothing ticked - choose at least one change.")
    _reset(phase)

    def run():
        try:
            (preview if phase == "preview" else apply)(cfg)
            JOB["state"] = "done"
        except Exception as e:
            log.exception("re-organize %s failed", phase)
            JOB.update(state="error", error=str(e)[:200])
        finally:
            JOB["item"] = ""
            _lock.release()
    threading.Thread(target=run, daemon=True, name=f"reorganize-{phase}").start()
    return True


def status():
    out = dict(JOB)
    out["changes"] = [{"from": c["from"], "to": c["to"], "why": c.get("why") or "Better name",
                       **({"dismissed": True} if c.get("dismissed") else {})} for c in JOB["changes"]]
    return out
