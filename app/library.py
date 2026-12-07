"""Library: the Unsorted list (everything waiting for your OK), Organize, and file actions in the Collection.

Flow: Search -> Downloads -> Unsorted -> Collection. Finished downloads and files dropped (or sent back)
into Unsorted are planned by the worker (details, TMDb, the new name) and wait here as Pending. Organize
moves the ticked ones into the Collection. Every move is recorded, so it can be undone ("Send back").
"""
import json
import logging
import os
import re
import shutil
import threading
import time

from . import activity, config, folderguard, folders, memory, naming, processor, reorganize

log = logging.getLogger("scanarr.library")

TYPES = ("movies", "tv", "xxx", "other")
RECYCLE = "Recycle"


# ---------------------------------------------------------------- the Unsorted list
def _rel(p, root):
    try:
        return os.path.relpath(p, root).replace(os.sep, "/") if p and root else ""
    except ValueError:
        return p or ""


def _status(r):
    if any(it.get("returned") for it in r["items"]) or (r.get("reason") or "").startswith("undone"):
        return "returned"
    return "pending"


def unsorted_view(cfg, torrents=None):
    """What Library > Unsorted shows: pending items (with their plan), items still being fetched, and the
    fixes from Find fixes."""
    try:
        folders.attach(cfg)
        root = config.completed_dir(cfg)
        unsorted = config.kind_dir(cfg, "unsorted")
    except folders.FoldersUnavailable:
        root = unsorted = None
    out = []
    for r in activity.reviews():
        items = []
        for it in r["items"]:
            items.append({"subs": sorted((it.get("subs") or {}).keys()), "subs_missing": it.get("subs_missing"),
                          "src": it.get("src"), "src_name": os.path.basename(it.get("src") or ""),
                          "dst_rel": _rel(it.get("dst"), root), "info": it.get("info") or {},
                          "kind": it.get("kind") or r["kind"]})
        info = next((i["info"] for i in items if i["info"]), {})
        size = 0
        for it in r["items"]:
            try:
                size += os.path.getsize(it.get("src") or "")
            except OSError:
                pass
        out.append({"id": r["id"], "label": r["label"], "kind": r["kind"], "reason": r.get("reason") or "",
                    "status": _status(r), "items": items, "info": info, "size": size, "ts": r["ts"],
                    "hash": r.get("hash") or "", "nsfw": r["kind"] == "xxx"})
    fetching = []
    for t in torrents or []:
        tags = set(processor._tags(t))
        if t.get("progress", 0) >= 1 and not tags & {processor.DONE_TAG, processor.REVIEW_TAG, processor.PEEK_TAG}:
            fetching.append({"label": t["name"], "size": t.get("size", 0), "why": "getting details"})
    if unsorted and os.path.isdir(unsorted):
        reviewed = activity.reviewed_paths()
        for p, n, size in processor._unsorted_candidates(unsorted, time.time() + processor.STABLE_SECONDS):
            if p not in reviewed and not processor._in_torrent(p):
                fetching.append({"label": n, "size": size, "why": "waiting for its turn"})
    fixes = []
    job = reorganize.status()
    if job.get("phase") == "preview" and job.get("state") == "done":
        for i, c in enumerate(job.get("changes") or []):
            if c.get("dismissed"):
                continue
            fixes.append({"index": i, "from": c.get("from"), "to": c.get("to"), "why": c.get("why") or "Better name"})
    return {"items": out, "fetching": fetching[:200], "fixes": fixes, "check": {k: job.get(k) for k in ("state", "phase", "done", "total", "error")},
            "approve": bool(cfg.get("approve_moves", True))}


# ---------------------------------------------------------------- change an item (type, title, year, language, name)
def _base_and_files(items):
    srcs = [it["src"] for it in items if it.get("src")]
    if not srcs:
        raise ValueError("nothing to plan")
    base = os.path.commonpath([os.path.dirname(s) for s in srcs])
    files = []
    for s in srcs:
        try:
            size = os.path.getsize(s)
        except OSError:
            raise ValueError(f"file missing: {os.path.basename(s)}")
        files.append({"name": os.path.relpath(s, base).replace(os.sep, "/"), "size": size})
    return base, files


def replan(rid, changes, cfg):
    """Plan an item again with what you changed. changes: kind, title, year, language, tmdb_id."""
    r = activity.get_review(rid)
    if not r or r["status"] != "pending":
        raise ValueError("item not found")
    folders.attach(cfg)
    kind = changes.get("kind") or r["kind"]
    if kind not in TYPES:
        raise ValueError("unknown type")
    returned = any(it.get("returned") for it in r["items"])
    base, files = _base_and_files(r["items"])
    note = {"kind": kind}
    for k in ("title", "year", "language", "tmdb_id"):
        v = changes.get(k)
        if v not in (None, ""):
            note[k] = int(v) if k in ("year", "tmdb_id") and str(v).isdigit() else v
    if note.get("title") and not note.get("year") and kind == "movies":
        note.pop("year", None)
    label = r["label"]
    if note.get("title") and kind in ("xxx", "other"):
        label = note["title"] + (f" ({note['year']})" if note.get("year") else "")
    _, tmdb = processor.make_clients(cfg)
    reason = ""
    try:
        items, kind = processor.plan_any(label, files, kind, cfg, tmdb, note=note if kind in ("movies", "tv") else None,
                                         base=base)
    except processor.NeedsReview as e:
        reason = e.args[0]
        items = e.args[1] if len(e.args) > 1 else []
    if not items:
        raise ValueError(reason or "no video found")
    old_subs = {it.get("src"): (it.get("subs"), it.get("subs_missing")) for it in r["items"]}
    for it in items:
        it["src"] = os.path.join(base, *it["src_rel"].split("/"))
        if returned:
            it["returned"] = True
        subs, missing = old_subs.get(it["src"], (None, None))
        if subs and kind in ("movies", "tv"):
            it["subs"], it["subs_missing"] = subs, missing or []
        elif subs:
            processor.drop_prefetched([{"subs": subs}])
        if kind in ("xxx", "other"):
            it.setdefault("info", {"title": changes.get("title") or naming.tidy(label)})
    activity.update_review(rid, kind, reason, items)
    if changes.get("remember", True):
        if kind in ("xxx", "other") and kind != r["kind"]:
            memory.learn(naming.studio_key(r["label"]), kind=kind)
        elif kind in ("movies", "tv") and (changes.get("title") or changes.get("tmdb_id")):
            memory.learn(naming.title_key(r["label"]), kind=kind, title=note.get("title"), year=note.get("year"),
                           language=note.get("language"), tmdb_id=note.get("tmdb_id"))
    return activity.get_review(rid)


def refresh_stale(cfg):
    """Items planned before a parser improvement still carry video-site junk in their title
    ('Untitled List ... Full Movie'). Plan those again; anything you named or edited is left alone."""
    n = 0
    for r in activity.reviews():
        if r.get("status") != "pending" or not r.get("reason") or r.get("kind") not in ("movies", "tv"):
            continue
        title = ((r["items"] or [{}])[0].get("info") or {}).get("title") or ""
        if naming.web_title(r["label"]) == r["label"] or not naming._WEB_HINT.search(title):
            continue
        try:
            replan(r["id"], {"remember": False}, cfg)
            n += 1
        except Exception as e:
            log.warning("re-plan %s: %s", r["label"], e)
    return n


def set_names(rid, names, cfg):
    """You typed a different file name or folder: names = [path relative to the Collection] per item."""
    r = activity.get_review(rid)
    if not r or r["status"] != "pending":
        raise ValueError("item not found")
    folders.attach(cfg)
    root = config.completed_dir(cfg)
    if len(names) != len(r["items"]):
        raise ValueError("wrong number of names")
    for it, rel in zip(r["items"], names):
        rel = (rel or "").strip().lstrip("/\\")
        if not rel:
            raise ValueError("a name is empty")
        ext = os.path.splitext(it["src"])[1].lower()
        if not rel.lower().endswith(ext):
            rel += ext
        dst = os.path.normpath(os.path.join(root, *re.split(r"[\\/]", rel)))
        if not processor._under(dst, root):
            raise ValueError("a name points outside the Collection")
        it["dst"] = dst
    activity.update_review(rid, r["kind"], "", r["items"])      # you named it yourself: nothing left to check
    return activity.get_review(rid)


def candidates(rid, cfg, title=None):
    r = activity.get_review(rid)
    if not r:
        raise ValueError("item not found")
    info = next((it.get("info") for it in r["items"] if it.get("info")), {}) or {}
    q = title or info.get("title") or naming.tidy(r["label"])
    _, tmdb = processor.make_clients(cfg)
    return tmdb.candidates("tv" if r["kind"] == "tv" else "movie", q, None if title else info.get("year"))


# ---------------------------------------------------------------- Organize (move the ticked ones)
JOB = {"state": "idle", "done": 0, "total": 0, "item": "", "moved": 0, "failed": []}
_lock = threading.Lock()


def _forget_note(src):
    for p in (src + processor.NOTE_SUFFIX,):
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


def ready(r):
    """A missing year doesn't block: Title/Title.mkv is a valid name. Anything else needs a fix first."""
    why = r.get("reason") or ""
    return not why or why.startswith("no year")


def organize(ids, fixes, cfg):
    """Move the ticked Unsorted items (review ids) and Find fixes fixes (indexes) into the Collection."""
    folders.attach(cfg)                  # before the thread starts: a folder problem is reported, not swallowed
    if not _lock.acquire(blocking=False):
        raise ValueError("Organize is already running")
    JOB.update(state="running", done=0, total=len(ids) + len(fixes), item="", moved=0, failed=[])

    def run():
        try:
            unsorted = config.kind_dir(cfg, "unsorted")
            for rid in ids:
                r = activity.get_review(rid)
                JOB["item"] = (r or {}).get("label", "")
                try:
                    if not r or r["status"] != "pending":
                        raise ValueError("already handled")
                    if not ready(r):
                        raise ValueError(r["reason"])
                    targets = [_rel(it["dst"], config.completed_dir(cfg)) for it in r["items"]]
                    with processor.WORK_LOCK:
                        processor.approve_review(rid, targets, cfg)
                    try:
                        memory.record_review(r, cfg)
                    except Exception as e:     # memory is a nice-to-have, never a reason to fail
                        log.warning("memory: %s", e)
                    for it in r["items"]:
                        _forget_note(it["src"])
                        d = os.path.dirname(it["src"])
                        if processor._under(d, unsorted) and os.path.normcase(d) != os.path.normcase(unsorted):
                            processor._clear_leftovers(d, unsorted)
                            processor._cleanup_empty(d, stop_at=unsorted)
                    JOB["moved"] += 1
                except Exception as e:     # one problem doesn't stop the rest
                    JOB["failed"].append({"label": JOB["item"], "why": str(e)[:160]})
                JOB["done"] += 1
            if fixes:
                try:
                    reorganize.start("apply", cfg, selected=fixes)
                    while reorganize.status().get("state") == "running":
                        time.sleep(0.3)
                    st = reorganize.status()
                    JOB["moved"] += st.get("applied", 0)
                    JOB["failed"] += [{"label": f.get("path"), "why": f.get("why")} for f in st.get("failed", [])]
                except Exception as e:
                    JOB["failed"].append({"label": "Find fixes", "why": str(e)[:160]})
                JOB["done"] += len(fixes)
            processor.refresh_index(cfg)
        finally:
            JOB.update(state="done", item="")
            _lock.release()

    threading.Thread(target=run, daemon=True).start()
    return JOB


# ---------------------------------------------------------------- Collection: file actions
def _root(cfg):
    folders.attach(cfg)
    return os.path.realpath(config.completed_dir(cfg))


def _inside(cfg, rel):
    root = _root(cfg)
    full = os.path.realpath(os.path.join(root, (rel or "").replace("\\", "/").lstrip("/")))
    if full != root and not full.startswith(root + os.sep):
        raise ValueError("outside the Collection")
    return root, full


def _tops(cfg):
    root = _root(cfg)
    return {os.path.normcase(os.path.join(root, (cfg.get("subfolders") or {}).get(k) or k))
            for k in config.KINDS + ["unsorted"]} | {os.path.normcase(root), os.path.normcase(os.path.join(root, RECYCLE))}


def _safe_name(name):
    name = (name or "").strip()
    if not name or name in (".", "..") or re.search(r'[\\/:*?"<>|]', name):
        raise ValueError("that name isn't allowed (no / \\ : * ? \" < > |)")
    return name


def _record_move(src, dst, why):
    activity.add_rename(os.path.basename(src), src, dst, [])
    activity.log(os.path.basename(src), "renamed", dst, why)
    if os.path.isfile(dst):
        activity.library_remove(src)
        activity.library_add(dst)


def mkdir(cfg, rel, name):
    folderguard.guard()
    _, full = _inside(cfg, rel)
    p = os.path.join(full, _safe_name(name))
    if os.path.exists(p):
        raise ValueError("a folder with that name already exists")
    os.makedirs(p)
    return p


def rename(cfg, rel, name):
    folderguard.guard()
    _, full = _inside(cfg, rel)
    if os.path.normcase(full) in _tops(cfg):
        raise ValueError("main folders can't be renamed here")
    dst = os.path.join(os.path.dirname(full), _safe_name(name))
    if os.path.exists(dst):
        raise ValueError("something with that name is already there")
    with processor.WORK_LOCK:
        shutil.move(full, dst)
        if os.path.isfile(dst):
            _move_sidecars(full, dst)
    _record_move(full, dst, "renamed in Library")
    return dst


def _move_sidecars(src, dst):
    """Subtitles (name.en.srt) and Scanarr's .nfo follow a renamed or moved video."""
    s0, d0 = os.path.splitext(src)[0], os.path.splitext(dst)[0]
    d = os.path.dirname(src)
    try:
        names = os.listdir(d)
    except OSError:
        return
    base = os.path.basename(s0)
    for n in names:
        if n.startswith(base + ".") and (n.lower().endswith(".srt") or n.lower().endswith(".nfo")):
            tail = n[len(base):]
            try:
                shutil.move(os.path.join(d, n), d0 + tail)
            except OSError:
                pass


def move(cfg, rels, dest_rel):
    folderguard.guard()
    _, dest = _inside(cfg, dest_rel)
    if not os.path.isdir(dest):
        raise ValueError("pick a folder to move into")
    done = []
    with processor.WORK_LOCK:
        for rel in rels:
            _, full = _inside(cfg, rel)
            if os.path.normcase(full) in _tops(cfg):
                raise ValueError("main folders can't be moved")
            if processor._under(dest, full):
                raise ValueError("can't move a folder into itself")
            dst = os.path.join(dest, os.path.basename(full))
            if os.path.exists(dst):
                raise ValueError(f"{os.path.basename(full)} is already in that folder")
            shutil.move(full, dst)
            if os.path.isfile(dst):
                _move_sidecars(full, dst)
            _record_move(full, dst, "moved in Library")
            done.append(dst)
    return done


def recycle(cfg, rels):
    """Nothing is deleted: items go to Collection/Recycle (empty it yourself when you're sure)."""
    folderguard.guard()
    root = _root(cfg)
    bin_ = os.path.join(root, RECYCLE)
    os.makedirs(bin_, exist_ok=True)
    done = []
    with processor.WORK_LOCK:
        for rel in rels:
            _, full = _inside(cfg, rel)
            if os.path.normcase(full) in _tops(cfg) or processor._under(full, bin_):
                raise ValueError("that can't be recycled")
            dst = os.path.join(bin_, os.path.basename(full))
            n = 2
            while os.path.exists(dst):
                stem, ext = os.path.splitext(os.path.basename(full))
                dst = os.path.join(bin_, f"{stem} ({n}){ext}")
                n += 1
            shutil.move(full, dst)
            if os.path.isfile(dst):
                _move_sidecars(full, dst)
            _record_move(full, dst, "moved to Recycle")
            done.append(dst)
    return done


def _kind_from_path(cfg, full):
    root = _root(cfg)
    first = os.path.relpath(full, root).replace(os.sep, "/").split("/")[0].lower()
    for k in ("movies", "tv", "xxx", "other"):
        if first == ((cfg.get("subfolders") or {}).get(k) or k).lower():
            return k
    return None


def edit_fix(index, cfg):
    """Edit a suggested fix: the file goes back to Unsorted (status Returned) where every field can be changed,
    and the fix leaves the list."""
    job = reorganize.status()
    changes = job.get("changes") or []
    if job.get("phase") != "preview" or not 0 <= index < len(changes):
        raise ValueError("fix not found - run Find fixes again")
    rel = changes[index].get("from")
    if not rel:
        raise ValueError("fix not found")
    done = send_back(cfg, [rel])
    reorganize.dismiss(index)
    return done


def send_back(cfg, rels, kind=None):
    """Undo for the Collection: items go back to Unsorted and wait there (status Returned). kind = Set type."""
    folderguard.guard()
    if kind and kind not in TYPES:
        raise ValueError("unknown type")
    folders.attach(cfg)
    unsorted = config.kind_dir(cfg, "unsorted")
    os.makedirs(unsorted, exist_ok=True)
    done = []
    with processor.WORK_LOCK:
        for rel in rels:
            _, full = _inside(cfg, rel)
            if os.path.normcase(full) in _tops(cfg):
                raise ValueError("main folders can't be sent back; open one and pick what's inside")
            k = kind or _kind_from_path(cfg, full) or "movies"
            dst = os.path.join(unsorted, os.path.basename(full))
            if os.path.exists(dst):
                raise ValueError(f"Unsorted already has {os.path.basename(full)}")
            vids = []
            if os.path.isdir(full):
                for d, _dirs, names in os.walk(full):
                    for n in names:
                        p = os.path.join(d, n)
                        if n.lower().endswith(".nfo") and naming.is_scanarr_nfo(p):
                            os.remove(p)          # rewritten when it's organized again
                        elif processor.is_video(n, os.path.getsize(p)):
                            vids.append(os.path.relpath(p, full))
            else:
                nfo = os.path.splitext(full)[0] + ".nfo"
                if os.path.exists(nfo) and naming.is_scanarr_nfo(nfo):
                    os.remove(nfo)
                vids.append("")
            shutil.move(full, dst)
            if os.path.isfile(dst):
                _move_sidecars(full, dst)
            for v in vids:
                video = os.path.join(dst, v) if v else dst
                with open(video + processor.NOTE_SUFFIX, "w", encoding="utf-8") as f:
                    json.dump({"kind": k, "returned": True, "source": "returned"}, f)
                activity.library_remove(os.path.join(full, v) if v else full)
            activity.add_rename(os.path.basename(full), full, dst, [])
            activity.log(os.path.basename(full), "undone", dst, "sent back to Unsorted" + (f" as {k}" if kind else ""))
            done.append(dst)
    return done
