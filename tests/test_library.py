"""1.7.0: Ask me first, NSFW to Extras, Library > Unsorted (change, Organize) and Collection file actions."""
import json
import os
import time

from app import config, library, memory, naming, processor
from tests.test_flow import FakeQB, NoSubs, NoTMDb, REV, cfg_for, env, mk, movie_torrent, MB  # noqa: F401


def _wait_job():
    for _ in range(200):
        if library.JOB["state"] != "running":
            return
        time.sleep(0.02)


def _ask_first(cfg):
    cfg["approve_moves"] = True
    config.save(cfg)
    return cfg


def test_nsfw_names():
    for n in ["MylfLabs", "MylfLabs.24.11.30.Some.Name.XXX.1080p", "Vixen.24.01.05.Jane.Doe.2160p",
              "[Brazzers] Title 1080p", "Some.Title.XXX.720p"]:
        assert naming.looks_nsfw(n), n
    for n in ["Night.of.the.Living.Dead.1968.1080p", "Bang.Bang.2014.1080p", "Private.Practice.S01E01",
              "The.Daily.Show.2024.11.30.Guest.720p", "Babes.in.Toyland.1934", "Deeper.2025.1080p", "Dark.S01E01"]:
        assert not naming.looks_nsfw(n), n


def test_ask_me_first_waits_in_unsorted_and_organize_moves(tmp_path):
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = _ask_first(cfg_for(qb))
    assert processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV) == 0
    movie = tmp_path / "completed/Movies/Inception (2010)/Inception (2010).mkv"
    assert not movie.exists()                         # nothing moved yet
    view = library.unsorted_view(cfg)
    assert len(view["items"]) == 1
    it = view["items"][0]
    assert it["status"] == "pending" and it["reason"] == "" and it["items"][0]["dst_rel"].startswith("Movies/")
    library.organize([it["id"]], [], cfg)
    _wait_job()
    assert library.JOB["failed"] == [] and library.JOB["moved"] == 1
    assert movie.exists()
    mem = json.load(open(memory.path()))
    assert mem["organized"][-1]["original"].startswith("Inception") and mem["organized"][-1]["type"] == "movie"


def test_nsfw_labelled_movies_goes_to_extras(tmp_path):
    name = "MylfLabs.24.11.30.Some.Name.XXX.1080p"
    t, files = movie_torrent(tmp_path, name=name)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = _ask_first(cfg_for(qb))
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    r = library.unsorted_view(cfg)["items"][0]
    assert r["kind"] == "xxx" and r["nsfw"]
    assert r["items"][0]["dst_rel"].startswith("Extras/MylfLabs/")
    assert len(r["items"]) == 1                       # the sample isn't kept


def test_set_type_nsfw_is_learned_for_the_studio(tmp_path):
    unsorted = tmp_path / "completed" / "Unsorted"
    mk(unsorted / "Acmeclips.Some.Scene.mp4", 200 * MB)
    os.utime(unsorted / "Acmeclips.Some.Scene.mp4", (time.time() - 3600,) * 2)
    qb = FakeQB(tmp_path)
    cfg = _ask_first(cfg_for(qb))
    processor.unsorted_pass(NoSubs(), NoTMDb(), cfg)
    r = library.unsorted_view(cfg)["items"][0]
    assert r["kind"] == "movies"
    library.replan(r["id"], {"kind": "xxx"}, cfg)
    r = library.unsorted_view(cfg)["items"][0]
    assert r["kind"] == "xxx" and r["items"][0]["dst_rel"].startswith("Extras/")
    assert memory.rule("studio:acmeclips")["kind"] == "xxx"
    # the next release from that studio goes to Extras by itself
    items, kind = processor.plan_any("Acmeclips.Other.Scene", [{"name": "a.mp4", "size": 200 * MB}], "movies", cfg, NoTMDb())
    assert kind == "xxx"


def test_set_title_and_names(tmp_path):
    unsorted = tmp_path / "completed" / "Unsorted"
    mk(unsorted / "home_video_final_v2.mp4", 200 * MB)
    os.utime(unsorted / "home_video_final_v2.mp4", (time.time() - 3600,) * 2)
    qb = FakeQB(tmp_path)
    cfg = _ask_first(cfg_for(qb))
    processor.unsorted_pass(NoSubs(), NoTMDb(), cfg)
    r = library.unsorted_view(cfg)["items"][0]
    library.replan(r["id"], {"kind": "movies", "title": "Family Trip", "year": "2024"}, cfg)
    r = library.unsorted_view(cfg)["items"][0]
    assert r["items"][0]["dst_rel"] == "Movies/Family Trip (2024)/Family Trip (2024).mp4"
    library.set_names(r["id"], ["Movies/Family Trip Oman (2024)/Family Trip Oman (2024)"], cfg)
    r = library.unsorted_view(cfg)["items"][0]
    assert r["items"][0]["dst_rel"].endswith("Family Trip Oman (2024).mp4") and r["reason"] == ""


def test_collection_actions_and_send_back(tmp_path):
    qb = FakeQB(tmp_path)
    cfg = cfg_for(qb)
    movies = tmp_path / "completed" / "Movies"
    mk(movies / "Old (1999)" / "Old (1999).mkv", 200 * MB)
    (movies / "Old (1999)" / "Old (1999).en.srt").write_text("x")
    library.mkdir(cfg, "Movies", "Keep")
    assert (movies / "Keep").is_dir()
    with __import__("pytest").raises(ValueError):
        library.rename(cfg, "Movies", "Films")        # main folders stay
    library.rename(cfg, "Movies/Old (1999)/Old (1999).mkv", "Older (1999).mkv")
    assert (movies / "Old (1999)" / "Older (1999).mkv").exists()
    assert (movies / "Old (1999)" / "Older (1999).en.srt").exists()   # subtitles follow
    library.move(cfg, ["Movies/Old (1999)"], "Movies/Keep")
    assert (movies / "Keep" / "Old (1999)").is_dir()
    library.send_back(cfg, ["Movies/Keep/Old (1999)"], "xxx")
    back = tmp_path / "completed" / "Unsorted" / "Old (1999)"
    note = json.load(open(back / ("Older (1999).mkv" + processor.NOTE_SUFFIX)))
    assert note == {"kind": "xxx", "returned": True, "source": "returned"}
    library.recycle(cfg, ["Movies/Keep"])
    assert (tmp_path / "completed" / "Recycle" / "Keep").is_dir()
    with __import__("pytest").raises(ValueError):
        library.recycle(cfg, ["Movies"])


def test_check_collection_moves_nsfw_out_of_movies(tmp_path):
    from app import reorganize
    qb = FakeQB(tmp_path)
    cfg = cfg_for(qb)
    d = tmp_path / "completed" / "Movies" / "MylfLabs"
    mk(d / "MylfLabs.mp4", 200 * MB)
    (d / "MylfLabs.nfo").write_text(naming.NFO_MARK if hasattr(naming, "NFO_MARK") else "x")
    reorganize.start("preview", cfg)
    while reorganize.status()["state"] == "running":
        time.sleep(0.02)
    ch = reorganize.status()["changes"]
    assert len(ch) == 1 and ch[0]["why"] == "Extras in Movies" and ch[0]["to"].replace(os.sep, "/").startswith("Extras/MylfLabs/")
    reorganize.start("apply", cfg, selected=[0])
    while reorganize.status()["state"] == "running":
        time.sleep(0.02)
    assert (tmp_path / "completed" / "Extras" / "MylfLabs").is_dir()
    assert not d.exists() or not any(n.endswith(".nfo") for n in os.listdir(d))


def test_actions_work_with_settings_as_the_web_page_sends_them(tmp_path):
    """The endpoints pass config.load() (no folders filled in yet): Send back and Organize must fill them in."""
    qb = FakeQB(tmp_path)
    cfg_for(qb)                                         # qBittorrent answered once (cached), like the running app
    mk(tmp_path / "completed" / "Movies" / "MylfLabs" / "MylfLabs.mp4", 200 * MB)
    library.send_back(config.load(), ["Movies/MylfLabs"])
    assert (tmp_path / "completed" / "Unsorted" / "MylfLabs" / "MylfLabs.mp4").exists()
    library.organize([], [123], config.load())          # a fix index that doesn't exist: reported, no crash
    _wait_job()
    assert library.JOB["state"] == "done"


def test_check_collection_with_settings_as_the_web_page_sends_them(tmp_path):
    from app import reorganize
    qb = FakeQB(tmp_path)
    cfg_for(qb)
    mk(tmp_path / "completed" / "Movies" / "MylfLabs" / "MylfLabs.mp4", 200 * MB)
    assert reorganize.start("preview", config.load())
    while reorganize.status()["state"] == "running":
        time.sleep(0.02)
    st = reorganize.status()
    assert st["state"] == "done", st.get("error")
    assert st["changes"] and st["changes"][0]["why"] == "Extras in Movies"


def test_subtitles_are_found_while_fetching_and_used_by_organize(tmp_path):
    from tests.test_flow import FakeSubs
    t, files = movie_torrent(tmp_path)
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = _ask_first(cfg_for(qb))
    cfg["subtitle_languages"] = ["en"]
    config.save(cfg)
    subs = FakeSubs()
    processor.completed_pass(qb, subs, NoTMDb(), cfg, REV)
    assert len(subs.calls) == 1 and subs.calls[0][1]                  # searched on the original file, before Organize
    r = library.unsorted_view(cfg)["items"][0]
    assert r["items"][0]["subs"] == ["en"]
    library.organize([r["id"]], [], cfg)
    _wait_job()
    movie = tmp_path / "completed/Movies/Inception (2010)/Inception (2010).mkv"
    assert movie.exists() and movie.with_suffix(".en.srt").exists()
    assert not any(n.endswith(".scanarr-sub") for _, _, ns in os.walk(tmp_path) for n in ns)


def test_type_change_to_nsfw_drops_found_subtitles(tmp_path):
    from tests.test_flow import FakeSubs
    unsorted = tmp_path / "completed" / "Unsorted"
    mk(unsorted / "Some.Clip.2020.mp4", 200 * MB)
    os.utime(unsorted / "Some.Clip.2020.mp4", (time.time() - 3600,) * 2)
    qb = FakeQB(tmp_path)
    cfg = _ask_first(cfg_for(qb))
    cfg["subtitle_languages"] = ["en"]
    config.save(cfg)
    processor.unsorted_pass(FakeSubs(), NoTMDb(), cfg)
    assert (unsorted / "Some.Clip.2020.en.scanarr-sub").exists()
    r = library.unsorted_view(cfg)["items"][0]
    library.replan(r["id"], {"kind": "xxx"}, cfg)
    assert not (unsorted / "Some.Clip.2020.en.scanarr-sub").exists()


def test_edit_a_fix_sends_the_file_to_unsorted_and_drops_the_fix(tmp_path):
    """Fix rows were read-only. Edit turns one into a Returned item with the full editor, and keeps the other
    fixes' numbers."""
    from app import reorganize
    qb = FakeQB(tmp_path)
    cfg = cfg_for(qb)
    mk(tmp_path / "completed" / "Movies" / "MylfLabs" / "MylfLabs.mp4", 200 * MB)
    mk(tmp_path / "completed" / "Movies" / "Brazzers.Other.Clip.XXX" / "Brazzers.Other.Clip.XXX.mp4", 200 * MB)
    reorganize.start("preview", cfg)
    while reorganize.status()["state"] == "running":
        time.sleep(0.02)
    before = library.unsorted_view(cfg)["fixes"]
    assert len(before) == 2
    first, second = before[0], before[1]
    library.edit_fix(first["index"], config.load())
    after = library.unsorted_view(cfg)
    assert [f["index"] for f in after["fixes"]] == [second["index"]]            # the other fix keeps its number
    assert not os.path.exists(tmp_path / "completed" / first["from"])           # it left the Collection
    for root, _d, names in os.walk(tmp_path / "completed" / "Unsorted"):
        for n in names:
            os.utime(os.path.join(root, n), (time.time() - 3600,) * 2)
    cfg = _ask_first(cfg)
    processor.unsorted_pass(NoSubs(), NoTMDb(), cfg)                            # the next Unsorted pass picks it up
    got = library.unsorted_view(cfg)
    assert any(r["status"] == "returned" for r in got["items"])   # editable like any returned file
    reorganize.start("apply", cfg, selected=[second["index"]])                    # applying the rest still works
    while reorganize.status()["state"] == "running":
        time.sleep(0.02)
    assert reorganize.status()["applied"] == 1


def test_language_you_choose_wins_over_the_database(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    files = [{"name": "Film.2020.1080p.mkv", "size": 900 * MB}]

    class Match(NoTMDb):
        pass
    import app.matcher as matcher
    mp = __import__("pytest").MonkeyPatch()
    mp.setattr(matcher, "identify", lambda *a, **k: {"title": "Film", "year": 2020, "language": "en", "id": 1, "score": 2})
    try:
        items, kind = processor.plan_any("Film.2020.1080p", files, "movies", cfg, Match(),
                                         note={"kind": "movies", "title": "Film", "year": 2020, "language": "Malayalam"})
        assert "/Malayalam/" in items[0]["dst"].replace(os.sep, "/")
        items, _ = processor.plan_any("Film.2020.1080p", files, "movies", cfg, Match(), note={"kind": "movies"})
        assert "/English/" in items[0]["dst"].replace(os.sep, "/")              # no choice: the database decides
    finally:
        mp.undo()
