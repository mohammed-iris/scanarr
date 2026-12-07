"""End-to-end flow with a fake qBittorrent and real folders: temp -> completed -> rename."""
import os
import time

import pytest

from app import activity, config, folders, naming, processor


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "config" / "settings.json"))
    folders.clear()
    processor._backoff.clear()
    processor._housekeeping["day"] = None
    yield


class FakeQB:
    def __init__(self, root, torrents=(), files=None):
        self.root = root
        self.torrents, self._files = list(torrents), files or {}
        self.tags, self.deleted, self.stopped = {}, [], []

    def preferences(self):
        return {"save_path": str(self.root / "completed"), "temp_path_enabled": True,
                "temp_path": str(self.root / "temp")}

    def list(self):
        return [t for t in self.torrents if t["hash"] not in [d[0] for d in self.deleted]]

    def files(self, h):
        return self._files[h]

    def add_tag(self, h, tag):
        self.tags.setdefault(h, []).append(tag)
        for t in self.torrents:
            if t["hash"] == h:
                t["tags"] = ",".join(filter(None, [t.get("tags", ""), tag]))

    def delete(self, h, delete_files=True):
        self.deleted.append((h, delete_files))

    def control(self, action, hashes):
        self.stopped += hashes

    def close(self):
        pass


class NoSubs:
    enabled = False


class FakeSubs:
    """Records whether the ORIGINAL file existed when subtitles were fetched."""
    enabled = True

    def __init__(self):
        self.calls = []

    def fetch(self, lang, video, dest, **kw):
        self.calls.append((video, bool(video) and os.path.exists(video), kw.get("release"), kw.get("moviehash")))
        with open(dest, "w") as f:
            f.write("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
        return "hash match: test"


class NoTMDb:
    key = ""


class TMDbNoMatch:
    key = "x"
    def movie(self, t, y): return None
    def show(self, t, y): return None


def mk(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)


def cfg_for(qb):
    return folders.attach(config.load(), qb)


MB = 2 ** 20
REV = {"movies": "movies", "tv": "tv", "audio": "audio"}


def movie_torrent(root, name="Inception.2010.1080p.BluRay.x264-GRP", extra=()):
    inc = root / "completed" / "Incoming"
    files = [{"name": f"{name}/{name}.mkv", "size": 200 * MB},
             {"name": f"{name}/Sample/sample.mkv", "size": 60 * MB},
             {"name": f"{name}/{name}.nfo", "size": 100}] + list(extra)
    for f in files:
        mk(inc / f["name"], f["size"])
    t = {"hash": "h1", "name": name, "save_path": str(inc), "category": "movies", "tags": "",
         "progress": 1, "state": "uploading"}
    return t, files


def test_folders_come_from_qbit(tmp_path):
    qb = FakeQB(tmp_path)
    cfg = cfg_for(qb)
    assert cfg["folders"] == {"completed": str(tmp_path / "completed"), "temp": str(tmp_path / "temp")}
    assert config.kind_dir(cfg, "movies") == str(tmp_path / "completed" / "Movies")


def test_movie_renamed_in_place_subs_fetched_first_torrent_removed(tmp_path):
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    cfg["subtitle_languages"] = ["en"]
    subs = FakeSubs()
    assert processor.completed_pass(qb, subs, NoTMDb(), cfg, REV) == 1
    movie = tmp_path / "completed/Movies/Inception (2010)/Inception (2010).mkv"
    assert movie.exists()
    assert sorted(os.listdir(movie.parent)) == ["Inception (2010).en.srt", "Inception (2010).mkv", "Inception (2010).nfo"]
    assert naming.is_scanarr_nfo(str(movie.parent / "Inception (2010).nfo"))
    # subtitles searched on the original file, while it still had its release name
    video, existed, release, _ = subs.calls[0]
    assert existed and video.endswith("Inception.2010.1080p.BluRay.x264-GRP.mkv")
    assert release == "Inception.2010.1080p.BluRay.x264-GRP"
    # original name gone (renamed, not copied); torrent + junk removed; no seeding
    assert not (tmp_path / "completed/Incoming/Inception.2010.1080p.BluRay.x264-GRP/Inception.2010.1080p.BluRay.x264-GRP.mkv").exists()
    assert qb.deleted == [("h1", True)]
    assert activity.renames()[0]["dst"] == str(movie)


def test_waits_while_still_in_temp_or_incomplete(tmp_path):
    t, files = movie_torrent(tmp_path)
    t["save_path"] = str(tmp_path / "temp")  # qBit hasn't moved it yet
    qb = FakeQB(tmp_path, [t], {"h1": files})
    assert processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), REV) == 0
    t2, files2 = movie_torrent(tmp_path)
    mk(tmp_path / "completed/Incoming" / files2[0]["name"], 10 * MB)  # still being written
    qb2 = FakeQB(tmp_path, [t2], {"h1": files2})
    assert processor.completed_pass(qb2, NoSubs(), NoTMDb(), cfg_for(qb2), REV) == 0
    assert qb2.deleted == []


def test_uncertain_goes_to_review_untouched_then_approve(tmp_path, monkeypatch):
    t, files = movie_torrent(tmp_path, name="xyz.1080p.WEB")
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    processor.completed_pass(qb, NoSubs(), TMDbNoMatch(), cfg, REV)
    src = tmp_path / "completed/Incoming/xyz.1080p.WEB/xyz.1080p.WEB.mkv"
    assert src.exists() and qb.stopped == ["h1"] and qb.deleted == []
    r = activity.reviews()[0]
    assert r["hash"] == "h1" and len(r["items"]) == 1
    # user fixes the name in the UI
    monkeypatch.setattr(processor, "QBit", type("Q", (), {"from_cfg": staticmethod(lambda q: qb)}))
    monkeypatch.setattr(processor.folders, "attach", lambda c, qb_=None: (c.update(folders=cfg["folders"]) or c))
    processor.approve_review(r["id"], ["Movies/My Film (2021)/My Film (2021)"], config.load())
    assert (tmp_path / "completed/Movies/My Film (2021)/My Film (2021).mkv").exists()
    assert not src.exists() and qb.deleted == [("h1", True)]


def test_never_overwrites_existing(tmp_path):
    mk(tmp_path / "completed/Movies/Inception (2010)/Inception (2010).mkv", 5 * MB)
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), REV)
    assert os.path.getsize(tmp_path / "completed/Movies/Inception (2010)/Inception (2010).mkv") == 5 * MB
    assert "already exists" in activity.reviews()[0]["reason"]


def test_undo_restores_original(tmp_path):
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    cfg["subtitle_languages"] = ["en"]
    processor.completed_pass(qb, FakeSubs(), NoTMDb(), cfg, REV)
    rid = activity.renames()[0]["id"]
    processor.undo(rid, cfg)
    # from Incoming: back to its original name, but in Unsorted, where Organize now / Needs review can handle it
    back = tmp_path / "completed/Unsorted/Inception.2010.1080p.BluRay.x264-GRP.mkv"
    assert back.exists() and back.with_suffix(".en.srt").exists()
    assert not (tmp_path / "completed/Movies/Inception (2010)").exists()  # empty folder cleaned up
    rev = activity.reviews()
    assert len(rev) == 1 and rev[0]["items"][0]["src"] == str(back) and rev[0]["items"][0]["dst"].endswith("Inception (2010).mkv")
    assert activity.review_exists_for(str(back))          # Unsorted won't rename it again behind your back
    assert activity.renames()[0]["undone"]


def test_season_pack(tmp_path):
    inc = tmp_path / "completed/Incoming"
    name = "Fool.Night.S01.1080p.WEB.H264-SUGOI"
    files = []
    for e in (1, 2):
        rel = f"{name}/Fool.Night.S01E0{e}.1080p.WEB.H264-SUGOI.mkv"
        mk(inc / rel, 120 * MB)
        files.append({"name": rel, "size": 120 * MB})
    t = {"hash": "h2", "name": name, "save_path": str(inc), "category": "tv", "tags": "", "progress": 1, "state": "stalledUP"}
    qb = FakeQB(tmp_path, [t], {"h2": files})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), REV)
    assert sorted(os.listdir(tmp_path / "completed/TV/Fool Night/Season 01")) == [
        "Fool Night S01E01.mkv", "Fool Night S01E02.mkv"]


def test_other_types_kept_and_torrent_removed_without_files(tmp_path):
    d = tmp_path / "completed/Audio"
    mk(d / "Album/01.flac", 30 * MB)
    t = {"hash": "h3", "name": "Album", "save_path": str(d), "category": "audio", "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"h3": [{"name": "Album/01.flac", "size": 30 * MB}]})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), REV)
    assert (d / "Album/01.flac").exists() and qb.deleted == [("h3", False)]


def test_guard_blocks_exe_in_movie(tmp_path):
    t = {"hash": "bad", "name": "New.Movie.2026.1080p", "category": "movies", "tags": "", "progress": 0.1, "state": "downloading"}
    qb = FakeQB(tmp_path, [t], {"bad": [{"name": "New.Movie/setup.exe", "size": 1000},
                                         {"name": "New.Movie/readme.txt", "size": 10}]})
    processor.guard_pass(qb, config.load(), REV)
    assert qb.deleted == [("bad", True)]
    assert activity.recent()[0]["status"] == "blocked"


def test_guard_allows_software(tmp_path):
    t = {"hash": "ok", "name": "Tool", "category": "software", "tags": "", "progress": 0.1}
    qb = FakeQB(tmp_path, [t], {"ok": [{"name": "Tool/setup.exe", "size": 1000}]})
    processor.guard_pass(qb, config.load(), {**REV, "software": "software"})
    assert qb.deleted == []


def test_dead_torrent_flagged_and_removed(tmp_path):
    old = time.time() - 7 * 3600
    t = {"hash": "d", "name": "Dead", "category": "movies", "tags": "", "progress": 0.0,
         "state": "stalledDL", "last_activity": old, "added_on": old}
    qb = FakeQB(tmp_path, [t], {})
    cfg = config.load()
    processor.dead_pass(qb, cfg, REV)
    assert qb.tags["d"] == [processor.DEAD_TAG]
    t["tags"] = ""
    cfg["dead_action"] = "remove"
    processor.dead_pass(qb, cfg, REV)
    assert qb.deleted == [("d", True)]


def test_unsorted_drop_folder(tmp_path):
    qb = FakeQB(tmp_path)
    cfg = cfg_for(qb)
    f = tmp_path / "completed/Unsorted/The.Bear.S02E03.1080p.WEB.mkv"
    mk(f, 80 * MB)
    old = time.time() - 600
    os.utime(f, (old, old))
    assert processor.unsorted_pass(NoSubs(), NoTMDb(), cfg) == 1
    assert (tmp_path / "completed/TV/The Bear/Season 02/The Bear S02E03.mkv").exists()


def test_subtitle_retry_queue(tmp_path):
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    cfg["subtitle_languages"] = ["en"]

    class NotYet(FakeSubs):
        def fetch(self, *a, **k): return None
    processor.completed_pass(qb, NotYet(), NoTMDb(), cfg, REV)
    assert activity.pending_subs_count() == 1
    activity._q("UPDATE subs_pending SET next_try=0")
    # retry: search by the stored hash, no file access; the find is parked on the SSD
    found = FakeSubs()
    processor.subs_search_pass(found, cfg)
    assert found.calls[0][0] is None and found.calls[0][3]  # no video path, hash supplied
    srt = tmp_path / "completed/Movies/Inception (2010)/Inception (2010).en.srt"
    assert not srt.exists() and len(activity.ready_subs()) == 1
    # next time the HDD is awake it's moved into place
    processor.subs_deliver_pass()
    assert srt.exists() and activity.pending_subs_count() == 0


def test_bundled_subtitle_used(tmp_path):
    name = "Inception.2010.1080p.BluRay.x264-GRP"
    t, files = movie_torrent(tmp_path, extra=[{"name": f"{name}/Subs/English.srt", "size": 500}])
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    cfg["subtitle_languages"] = ["en"]
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    assert (tmp_path / "completed/Movies/Inception (2010)/Inception (2010).en.srt").exists()


def test_torrent_added_directly_in_qbit_is_renamed(tmp_path):
    name = "The.Bear.S02E03.1080p.WEB.H264"
    base = tmp_path / "completed"  # qBit default save path, no category
    mk(base / f"{name}.mkv", 90 * MB)
    t = {"hash": "x1", "name": name, "save_path": str(base), "category": "", "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"x1": [{"name": f"{name}.mkv", "size": 90 * MB}]})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), REV)
    assert (base / "TV/The Bear/Season 02/The Bear S02E03.mkv").exists()
    assert qb.deleted == [("x1", True)]


def test_external_non_video_left_in_place(tmp_path):
    base = tmp_path / "completed"
    mk(base / "Some Album/01.flac", 30 * MB)
    t = {"hash": "x2", "name": "Some Album", "save_path": str(base), "category": "", "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"x2": [{"name": "Some Album/01.flac", "size": 30 * MB}]})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), REV)
    assert (base / "Some Album/01.flac").exists() and qb.deleted == [("x2", False)]


def test_external_disabled(tmp_path):
    base = tmp_path / "completed"
    mk(base / "Movie.2020.mkv", 90 * MB)
    t = {"hash": "x3", "name": "Movie.2020", "save_path": str(base), "category": "", "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"x3": [{"name": "Movie.2020.mkv", "size": 90 * MB}]})
    cfg = cfg_for(qb)
    cfg["process_external"] = False
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    assert (base / "Movie.2020.mkv").exists() and qb.deleted == []


def test_rename_window_and_housekeeping():
    import time as T
    cfg = config.load()
    at = lambda h, m: T.struct_time((2026, 11, 26, h, m, 0, 3, 330, 0))
    assert processor.in_window(cfg, at(15, 0))  # immediate by default
    cfg.update(rename_mode="window", rename_window={"start": "02:00", "end": "06:00"})
    assert processor.in_window(cfg, at(3, 0)) and not processor.in_window(cfg, at(15, 0))
    cfg["rename_window"] = {"start": "23:00", "end": "05:00"}  # crosses midnight
    assert processor.in_window(cfg, at(23, 30)) and processor.in_window(cfg, at(1, 0)) and not processor.in_window(cfg, at(12, 0))
    processor._housekeeping["day"] = None
    assert not processor.housekeeping_due(cfg, at(3, 0)) and processor.housekeeping_due(cfg, at(4, 10))


def test_window_defers_renaming(tmp_path, monkeypatch):
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    monkeypatch.setattr(processor, "QBit", type("Q", (), {"from_cfg": staticmethod(lambda q: qb)}))
    monkeypatch.setattr(processor, "in_window", lambda c, now=None: False)
    monkeypatch.setattr(processor, "housekeeping_due", lambda c, now=None: False)
    assert processor.run_once(config.load()) == 0 and qb.deleted == []
    assert processor.run_once(config.load(), manual=True) == 1  # "Check now" overrides


def test_library_index_answers_without_disk(tmp_path):
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    target = os.path.join(config.kind_dir(cfg, "movies"), "Inception (2010)", "Inception (2010).mp4")
    assert activity.library_find(target)  # any extension matches, answered from the SSD database
    assert activity.library_find(os.path.join(config.kind_dir(cfg, "tv"), "Nope")) is None


def test_not_ready_backs_off_then_goes_to_review(tmp_path, monkeypatch):
    t, files = movie_torrent(tmp_path)
    os.remove(tmp_path / "completed/Incoming" / files[0]["name"])  # file vanished
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    checks = {"n": 0}
    real = processor._ready
    monkeypatch.setattr(processor, "_ready", lambda *a: checks.__setitem__("n", checks["n"] + 1) or real(*a))
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)  # within backoff: no disk check
    assert checks["n"] == 1
    for _ in range(processor.MAX_NOT_READY):
        processor._backoff.get("h1", {}).update(until=0)
        processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    assert "aren't complete on disk" in activity.reviews()[0]["reason"]
    processor._backoff.clear()


def test_housekeeping_only_when_hdd_awake(tmp_path, monkeypatch):
    qb = FakeQB(tmp_path)
    monkeypatch.setattr(processor, "QBit", type("Q", (), {"from_cfg": staticmethod(lambda q: qb)}))
    ran = []
    monkeypatch.setattr(processor, "awake_housekeeping", lambda *a: ran.append(1) or 0)
    processor.run_once(config.load())              # nothing finished -> HDD left alone
    assert ran == []
    processor.run_once(config.load(), manual=True)  # Check now
    assert ran == [1]


def test_idle_cycle_never_touches_completed(tmp_path, monkeypatch):
    """With downloads in progress but nothing finished, a full cycle must not access the HDD."""
    downloading = {"hash": "d1", "name": "Some.Movie.2024.1080p", "category": "movies", "tags": "",
                   "progress": 0.4, "state": "downloading", "dlspeed": 1000, "save_path": str(tmp_path / "completed/Incoming")}
    qb = FakeQB(tmp_path, [downloading], {"d1": [{"name": "Some.Movie.2024.1080p.mkv", "size": 900 * MB}]})
    monkeypatch.setattr(processor, "QBit", type("Q", (), {"from_cfg": staticmethod(lambda q: qb)}))
    completed = str(tmp_path / "completed")
    touched = []
    import builtins
    import shutil as sh
    for mod, name in [(os, "stat"), (os, "listdir"), (os, "scandir"), (os, "walk"), (os.path, "exists"),
                      (os.path, "isfile"), (os.path, "isdir"), (os.path, "getsize"), (sh, "disk_usage"), (builtins, "open")]:
        real = getattr(mod, name)
        def spy(p=None, *a, _real=real, **k):
            if isinstance(p, (str, os.PathLike)) and str(p).startswith(completed):
                touched.append(str(p))
            return _real(p, *a, **k) if p is not None else _real(*a, **k)
        monkeypatch.setattr(mod, name, spy)
    activity.queue_sub(str(tmp_path / "completed/Movies/X (2020)/X (2020).mkv"), "en", {"hash": "abc"}, delay=0)
    processor.run_once(config.load())
    assert touched == []


XREV = {"xxx": "xxx", "other": "other", "audio": "audio"}


def test_xxx_folder_gets_tidy_name_and_undo(tmp_path):
    d = tmp_path / "completed/Extras"
    name = "Ersties.2023.Oral.Sex.Workshop.3.Action.1.XXX.1080p.HEVC.x265.PRT[XvX]"
    mk(d / name / f"{name}.mp4", 300 * MB)
    mk(d / name / "cover.jpg", 1000)
    t = {"hash": "x1", "name": name, "save_path": str(d), "content_path": str(d / name), "category": "xxx",
         "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"x1": [{"name": f"{name}/{name}.mp4", "size": 300 * MB}, {"name": f"{name}/cover.jpg", "size": 1000}]})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), XREV)
    new = d / "Ersties" / "Ersties - Oral Sex Workshop 3 Action 1 (2023)"       # Extras/<Studio>/...
    assert (new / "Ersties - Oral Sex Workshop 3 Action 1 (2023).mp4").exists() and (new / "cover.jpg").exists()
    assert qb.deleted == [("x1", False)]
    for r in activity.renames():                        # undo, newest first
        processor.undo(r["id"])
    assert (d / name / f"{name}.mp4").exists() and not new.exists()


def test_xxx_single_file_and_audio_untouched(tmp_path):
    d = tmp_path / "completed/Extras"
    mk(d / "PureTaboo.26.11.24.Some.Girl.XXX.720p.HEVC.x265.PRT.mkv", 200 * MB)
    a = tmp_path / "completed/Audio"
    mk(a / "Artist.-.Album.2020.FLAC/01.flac", 30 * MB)
    ts = [{"hash": "x2", "name": "PureTaboo.26.11.24.Some.Girl.XXX.720p.HEVC.x265.PRT", "save_path": str(d),
           "content_path": str(d / "PureTaboo.26.11.24.Some.Girl.XXX.720p.HEVC.x265.PRT.mkv"), "category": "xxx",
           "tags": "", "progress": 1, "state": "uploading"},
          {"hash": "a1", "name": "Artist.-.Album.2020.FLAC", "save_path": str(a), "content_path": str(a / "Artist.-.Album.2020.FLAC"),
           "category": "audio", "tags": "", "progress": 1, "state": "uploading"}]
    qb = FakeQB(tmp_path, ts, {"x2": [{"name": "PureTaboo.26.11.24.Some.Girl.XXX.720p.HEVC.x265.PRT.mkv", "size": 200 * MB}],
                               "a1": [{"name": "Artist.-.Album.2020.FLAC/01.flac", "size": 30 * MB}]})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), XREV)
    assert os.listdir(d) == ["PureTaboo"] and os.listdir(d / "PureTaboo") == ["PureTaboo - Some Girl (2026-11-24).mkv"]
    assert (a / "Artist.-.Album.2020.FLAC/01.flac").exists()


def test_xxx_without_studio_or_with_studio_folders_off(tmp_path):
    d = tmp_path / "completed/Extras"
    mk(d / "Some.Clip.Name.XXX.1080p.mkv", 200 * MB)
    mk(d / "Studio.2023.Other.Title.XXX.1080p.mkv", 200 * MB)
    ts = [{"hash": h, "name": n[:-4], "save_path": str(d), "content_path": str(d / n), "category": "xxx", "tags": "",
           "progress": 1, "state": "uploading"} for h, n in (("n1", "Some.Clip.Name.XXX.1080p.mkv"), ("n2", "Studio.2023.Other.Title.XXX.1080p.mkv"))]
    qb = FakeQB(tmp_path, ts, {"n1": [{"name": "Some.Clip.Name.XXX.1080p.mkv", "size": 200 * MB}],
                               "n2": [{"name": "Studio.2023.Other.Title.XXX.1080p.mkv", "size": 200 * MB}]})
    cfg = cfg_for(qb)
    cfg["extras_studio_folders"] = False
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, XREV)
    assert sorted(os.listdir(d)) == ["Some Clip Name.mkv", "Studio - Other Title (2023).mkv"]   # no studio: loose; setting off: flat


def test_tidy_never_renames_category_folder(tmp_path):
    d = tmp_path / "completed/Extras"
    mk(d / "a.mkv", 200 * MB)
    cfg = cfg_for(FakeQB(tmp_path))
    assert processor.tidy_rename("x", str(d), cfg) is None and (d / "a.mkv").exists()


def test_folder_index_and_finished_history(tmp_path):
    from app import main
    d = tmp_path / "completed/Extras"
    name = "Studio.2023.Some.Title.XXX.1080p.HEVC.x265-GRP"
    mk(d / f"{name}.mkv", 200 * MB)
    mk(tmp_path / "completed/Movies/Inception (2010)/Inception (2010).mkv", 200 * MB)
    t = {"hash": "x9", "name": name, "save_path": str(d), "content_path": str(d / f"{name}.mkv"), "category": "xxx",
         "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"x9": [{"name": f"{name}.mkv", "size": 200 * MB}]})
    cfg = cfg_for(qb)
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, XREV)
    processor.folder_index(cfg)
    fi = activity.kv_json("folder_index")["folders"]
    assert [i["name"] for i in fi["xxx"]["items"]] == ["Studio"]
    assert [i["name"] for i in fi["movies"]["items"]] == ["Inception (2010)"]
    done = main.finished_downloads(cfg, set())
    assert done and done[0]["name"] == name and done[0]["kind"] == "xxx" and done[0]["finished"]


def test_extras_is_the_adult_folder_and_old_xxx_moves(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    assert config.kind_dir(cfg, "xxx") == str(tmp_path / "completed" / "Extras")
    assert cfg["categories"]["xxx"] == "extras"
    rev = config.categories_rev(cfg)
    assert rev["extras"] == "xxx" and rev["xxx"] == "xxx"        # torrents added before 1.2.0 still handled
    mk(tmp_path / "completed/XXX/Old Thing.mkv", 10 * MB)
    mk(tmp_path / "completed/Extras/Clash.mkv", 10 * MB)
    mk(tmp_path / "completed/XXX/Clash.mkv", 10 * MB)
    assert processor.move_legacy_xxx(cfg) == 1
    assert (tmp_path / "completed/Extras/Old Thing.mkv").exists()
    assert (tmp_path / "completed/XXX/Clash.mkv").exists()           # never overwritten


def test_old_settings_migrate_to_extras(tmp_path):
    import json
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    with open(config.SETTINGS_FILE, "w") as f:
        json.dump({"subfolders": {"xxx": "XXX"}, "categories": {"xxx": "xxx"}}, f)
    c = config.load()
    assert c["subfolders"]["xxx"] == "Extras" and c["categories"]["xxx"] == "xxx"   # category kept for running torrents


class TMDbWithTitles:
    key = "x"
    def movie(self, t, y): return None
    def show(self, t, y): return {"title": "The Bear", "id": 136315}
    def episode_titles(self, show_id, season): return {3: "Sundae"} if (show_id, season) == (136315, 2) else {}


def test_episode_title_added_from_tmdb(tmp_path):
    qb = FakeQB(tmp_path)
    cfg = cfg_for(qb)
    f = tmp_path / "completed/Unsorted/The.Bear.S02E03.1080p.WEB.mkv"
    mk(f, 80 * MB)
    old = time.time() - 600
    os.utime(f, (old, old))
    assert processor.unsorted_pass(NoSubs(), TMDbWithTitles(), cfg) == 1
    assert (tmp_path / "completed/TV/The Bear/Season 02/The Bear S02E03 - Sundae.mkv").exists()


def test_undo_outside_incoming_restores_in_place(tmp_path):
    from app import processor as p
    cfg = {"subfolders": {"incoming": "Incoming", "unsorted": "Unsorted"}}
    assert p._undo_target("/data/completed/Movies/Old Name (2010)/Old Name (2010).mkv", cfg)[1] is False   # re-organize
    assert p._undo_target("/data/completed/Extras/Studio.2023.Title.XXX.mkv", cfg)[1] is False              # tidied name
    assert p._undo_target("/data/completed/Incoming/x/y.mkv", cfg) == ("/data/completed/Unsorted/y.mkv", True)
    assert p._undo_target("/data/completed/Incoming/y.mkv", cfg) == ("/data/completed/Unsorted/y.mkv", True)
    cfg["subfolders"]["incoming"] = "Arrivals"
    assert p._undo_target("/data/completed/Incoming/y.mkv", cfg)[1] is False
    assert p._undo_target("/data/completed/Arrivals/y.mkv", cfg)[1] is True


def test_adult_added_as_other_goes_to_extras_without_tracker_nfo(tmp_path):
    """The reported case: an adult torrent added as Other landed in Other/, folder and tracker .nfo kept."""
    o = tmp_path / "completed/Other"
    name = "PervPrincipal.26.11.09.Lucy.Foxx.XXX.1080p.MP4-WRB[XC]"
    mk(o / name / f"{name}.mp4", 300 * MB)
    mk(o / name / "Torrent Downloaded From XXXClub.to .nfo", 100)
    mk(o / name / "Read Me.txt", 100)
    t = {"hash": "o1", "name": name, "save_path": str(o), "content_path": str(o / name), "category": "other",
         "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"o1": [{"name": f"{name}/{name}.mp4", "size": 300 * MB},
                                       {"name": f"{name}/Torrent Downloaded From XXXClub.to .nfo", "size": 100},
                                       {"name": f"{name}/Read Me.txt", "size": 100}]})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), XREV)
    e = tmp_path / "completed/Extras"
    assert os.listdir(e / "PervPrincipal") == ["PervPrincipal - Lucy Foxx (2026-11-09).mp4"]   # one video: no folder
    assert not os.path.exists(o / name) and os.listdir(o) == []


def test_other_download_that_isnt_adult_stays_in_other_but_loses_tracker_junk(tmp_path):
    o = tmp_path / "completed/Other"
    name = "Some.Concert.Recording.1080p"
    mk(o / name / f"{name}.mkv", 300 * MB)
    mk(o / name / "tracker.nfo", 100)
    t = {"hash": "o2", "name": name, "save_path": str(o), "content_path": str(o / name), "category": "other",
         "tags": "", "progress": 1, "state": "uploading"}
    qb = FakeQB(tmp_path, [t], {"o2": [{"name": f"{name}/{name}.mkv", "size": 300 * MB}, {"name": f"{name}/tracker.nfo", "size": 100}]})
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg_for(qb), XREV)
    (folder,) = os.listdir(o)
    assert os.listdir(o / folder) == [f"{folder}.mkv"] and not (tmp_path / "completed/Extras").exists()


def test_clear_release_junk_keeps_a_readme_without_video(tmp_path):
    d = tmp_path / "pack"
    mk(d / "setup.iso", 10 * MB)
    mk(d / "readme.txt", 10)
    processor.clear_release_junk(str(d))
    assert (d / "readme.txt").exists()
