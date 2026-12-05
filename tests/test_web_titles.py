"""Video-site file names and organizing items without a year."""
import threading

from app import config, library, naming, processor
from tests.test_flow import FakeQB, NoSubs, NoTMDb, REV, cfg_for, env, movie_torrent  # noqa: F401


def test_web_titles():
    cases = {
        "Untitled List കിലുക്കം | Kilukkam | Mohanlal, Jagathi & Revathi | Full Movie.mp4": "Kilukkam",
        "Untitled List Vietnam Colony Malayalam Full Movie | Siddique-Lal | Mohanlal.mkv": "Vietnam Colony",
        "Untitled List Sandesham Full Movie.mp4": "Sandesham",
        "Untitled List Ramji Rao Speaking | Full Movie.mp4": "Ramji Rao Speaking",
        "Untitled List Godfather Malayalam Full Movie | Mukesh | Kanaka | Innocent.webm": "Godfather",
    }
    for name, title in cases.items():
        assert naming.parse(name, "movie")["title"] == title, name
    p = naming.parse("Kireedam (1989) Malayalam Full Movie | Mohanlal.mp4", "movie")
    assert (p["title"], p["year"]) == ("Kireedam", 1989)


def test_release_names_untouched():
    for name in ["Inception.2010.1080p.BluRay.x265-GRP.mkv", "The Movie (2019).mkv",
                 "Spider-Man - No Way Home (2021).mkv", "Breaking.Bad.S01E01.720p.mkv"]:
        assert naming.web_title(name) == name


def test_missing_year_does_not_block_organize(tmp_path):
    t, files = movie_torrent(tmp_path, name="Untitled List Sandesham Full Movie")
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    cfg["approve_moves"] = True
    config.save(cfg)
    processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    it = library.unsorted_view(cfg)["items"][0]
    assert it["reason"].startswith("no year") and library.ready(it)
    library.organize([it["id"]], [], cfg)
    for _ in range(1500):
        if library.JOB["state"] != "running" and not library._lock.locked():
            break
        threading.Event().wait(0.02)     # time.sleep may be patched by other tests
    assert library.JOB["failed"] == [] and library.JOB["moved"] == 1
    assert (tmp_path / "completed/Movies/Sandesham/Sandesham.mkv").exists()


def test_other_reasons_still_block():
    assert not library.ready({"reason": "no TMDb match for 'x'"})
    assert library.ready({"reason": ""})


def test_scan_replans_items_planned_by_the_old_parser(tmp_path):
    t, files = movie_torrent(tmp_path, name="Untitled List Sandesham Full Movie")
    qb = FakeQB(tmp_path, [t], {"h1": files})
    cfg = cfg_for(qb)
    cfg["approve_moves"] = True
    config.save(cfg)
    new = naming.web_title
    naming.web_title = lambda n: n                                  # the old parser
    try:
        processor.completed_pass(qb, NoSubs(), NoTMDb(), cfg, REV)
    finally:
        naming.web_title = new
    assert "Untitled List" in library.unsorted_view(cfg)["items"][0]["info"]["title"]
    assert library.refresh_stale(cfg) == 1
    assert library.unsorted_view(cfg)["items"][0]["info"]["title"] == "Sandesham"
    assert library.refresh_stale(cfg) == 0


def test_year_kept_from_dropped_segment():
    for name, want in {
        "Untitled List Godfather Malayalam Full Movie ｜ Mukesh ｜ Kanaka ｜ Siddique Lal (2000)": ("Godfather", 2000),
        "Untitled List Vietnam Colony Malayalam Full Movie | Siddique-Lal | Mohanlal | (1992)": ("Vietnam Colony", 1992),
        "Untitled List കിലുക്കം | Kilukkam | Mohanlal, Jagathi & Revathi | Super Malayalam Comedy Entertainment Full Movie (1991)": ("Kilukkam", 1991),
    }.items():
        p = naming.parse(name, "movie")
        assert (p["title"], p["year"]) == want, name


def test_check_collection_cleans_already_filed_video_site_names(tmp_path):
    from app import reorganize
    from tests.test_flow import mk, MB
    cfg = cfg_for(FakeQB(tmp_path))
    name = "Untitled List Godfather Malayalam Full Movie ｜ Mukesh ｜ Kanaka ｜ Siddique Lal (2000)"
    old = tmp_path / f"completed/Movies/Malayalam/{name}/{name}.webm"
    mk(old, 300 * MB)
    what, dst = reorganize.plan_one(str(old), 300 * MB, str(tmp_path / "completed/Movies"), "movies", cfg, NoTMDb(), {})
    assert what == "move"
    assert dst.endswith("Movies/Malayalam/Godfather (2000)/Godfather (2000).webm"), dst
