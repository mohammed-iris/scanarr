"""Fixes from the December 2026 audit: one test per finding."""
import time

import pytest
from fastapi.testclient import TestClient

from app import activity, addtorrent, auth, config, folders, indexers, setup_app, watch


@pytest.fixture()
def cfgdir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1
    yield tmp_path
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1


# --- S1: an indexer can't put a javascript: link on the result page
@pytest.mark.parametrize("raw,shown", [
    ("https://site.example/t/1", "https://site.example/t/1"),
    ("HTTP://site.example/x", "HTTP://site.example/x"),
    ("javascript:alert(document.cookie)", ""),
    (" JavaScript:alert(1)", ""),
    ("data:text/html,<script>x</script>", ""),
    ("", ""), (None, ""),
])
def test_indexer_page_links_are_web_links_only(raw, shown):
    assert indexers._web_link(raw) == shown


# --- S2: a "|" in the username no longer locks you out after signing in
def test_username_with_pipe_keeps_the_session(cfgdir):
    cfg = config.load()
    cfg["auth"].update(username="iris|home", password="a-long-password", secret="s" * 64)
    config.save(cfg)
    a = config.load()["auth"]
    assert auth.valid(auth.make_token(a))
    assert not auth.valid("iris|home|9999999999|bad")


# --- S3: folder names in Settings stay inside Completed
@pytest.mark.parametrize("name", ["../outside", "Movies/../../x", "a/b", "..", "", "  "])
def test_subfolder_names_must_be_one_folder(cfgdir, name):
    from app import main
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    s = c.get("/api/settings").json()
    s["subfolders"]["movies"] = name
    r = c.post("/api/settings", json=s)
    assert r.status_code == 400 and "single folder name" in r.json()["detail"]


def test_normal_subfolder_name_still_saves(cfgdir):
    from app import main
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    s = c.get("/api/settings").json()
    s["subfolders"]["movies"] = " Films/ "
    assert c.post("/api/settings", json=s).status_code == 200
    assert config.load()["subfolders"]["movies"] == "Films"


def test_a_save_with_a_blank_qbit_address_keeps_the_working_one(cfgdir):
    """1.9.1: saving a filter preset before Settings was opened sent the empty form, and qBittorrent's
    address was saved blank (searches then failed with "missing an 'http://' protocol")."""
    from app import main
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    s = c.get("/api/settings").json()
    s["qbit"]["url"] = "http://qbittorrent:8080"
    assert c.post("/api/settings", json=s).status_code == 200
    s["qbit"]["url"] = ""
    assert c.post("/api/settings", json=s).status_code == 200
    assert config.load()["qbit"]["url"] == "http://qbittorrent:8080"
    s["qbit"]["url"] = "http://other:9090"
    c.post("/api/settings", json=s)
    assert config.load()["qbit"]["url"] == "http://other:9090"   # a real change still saves


# --- S4: the wizard's folder checks can't be stepped around with ".."
@pytest.mark.parametrize("path,kind", [("/volume1/a/../../etc", "nas"), ("/Users/iris/../../System/x", "mac"),
                                       ("C:\\Scanarr\\..\\..\\Windows", "windows")])
def test_wizard_rejects_dotdot(path, kind):
    assert "'..'" in setup_app.path_format_problem(path, kind)


# --- C1: dismissed reviews survive the history cleanup (else Unsorted files come back)
def test_cleanup_keeps_dismissed_reviews(cfgdir):
    old = time.time() - 800 * 86400
    for status in ("pending", "dismissed", "done"):
        activity._q("INSERT INTO reviews(ts, label, hash, kind, reason, items, status) VALUES(?,?,?,?,?,?,?)",
                    (old, status, "", "tv", "", '[{"src": "/u/%s.mkv"}]' % status, status))
    assert activity.prune(365, 0) == 1
    assert {r["status"] for r in activity._q("SELECT status FROM reviews")} == {"pending", "dismissed"}
    assert activity.reviewed_paths() == {"/u/pending.mkv", "/u/dismissed.mkv"}
    assert activity.review_exists_for("/u/dismissed.mkv") and not activity.review_exists_for("/u/done.mkv")


# --- C2: a damaged magnet link gives a clear message, not a server error
def test_damaged_base32_magnet():
    with pytest.raises(addtorrent.BadTorrent, match="damaged"):
        addtorrent.read_magnet("magnet:?xt=urn:btih:" + "1" * 32)
    from app import main
    assert main._btih("magnet:?xt=urn:btih:" + "1" * 32, "") is None


# --- C3: qBittorrent saving inside the container is spotted (files would be lost on update)
def test_folders_not_on_a_mounted_disk(tmp_path):
    mi = tmp_path / "mountinfo"
    mi.write_text("22 1 0:21 / / rw - overlay overlay rw\n"
                  "30 22 8:1 /media /data/completed rw - ext4 /dev/sda1 rw\n"
                  "31 22 8:2 /ssd /data/temp rw - ext4 /dev/nvme0 rw\n"
                  "32 22 8:2 /my\\040files /data/my\\040files rw - ext4 /dev/nvme0 rw\n")
    ok = ["/data/completed", "/data/completed/Movies", "/data/temp", "/data/my files/x"]
    assert folders.not_mounted(ok, in_docker=True, mountinfo=str(mi)) == []
    assert folders.not_mounted(["/downloads", "/data/completedX"], in_docker=True, mountinfo=str(mi)) == ["/downloads", "/data/completedX"]
    assert folders.not_mounted(["/downloads"], in_docker=False, mountinfo=str(mi)) == []    # not in Docker: nothing to check


# --- P1: the Unsorted pass reads the reviews once, not once per file
def test_unsorted_reads_reviews_once(cfgdir, monkeypatch, tmp_path):
    from app import processor
    calls = []
    monkeypatch.setattr(activity, "reviewed_paths", lambda: calls.append(1) or set())
    monkeypatch.setattr(processor, "_unsorted_candidates", lambda root, now: [(f"/u/{i}.mkv", f"{i}.mkv", 1) for i in range(50)])
    monkeypatch.setattr(config, "kind_dir", lambda cfg, k: str(tmp_path))
    monkeypatch.setattr(processor, "_process_unsorted_file", lambda *a, **k: 0, raising=False)
    try:
        processor.unsorted_pass(None, None, {"folders": {"completed": str(tmp_path)}, "subfolders": {}})
    except Exception:
        pass   # only the review lookup matters here
    assert len(calls) == 1


# --- P3: saved searches don't grow forever
def test_watch_memory_is_capped(cfgdir, monkeypatch):
    wid = activity.watch_add("dune", "movies", {}, [f"old{i}" for i in range(watch.SEEN_MAX)])
    results = [{"title": f"Dune {i} 1080p", "infohash": f"new{i}", "seeders": 9, "size": 1, "category": "Movies", "kind": "movies"} for i in range(30)]

    async def fake_search(cfg, q, cat="all", src="torrent"):
        return {"results": results}
    from app import qbitsearch
    monkeypatch.setattr(qbitsearch, "search_torrents", fake_search)
    monkeypatch.setattr(watch, "notify", lambda *a, **k: True)
    import asyncio
    asyncio.run(watch.check(activity.watch_get(wid), {}))
    w = activity.watch_get(wid)
    assert len(w["seen"]) == watch.SEEN_MAX and w["seen"][:30] == [f"new{i}" for i in range(30)]   # newest kept
    assert "old0" in w["seen"] and f"old{watch.SEEN_MAX - 1}" not in w["seen"]                     # oldest dropped
    asyncio.run(watch.check(activity.watch_get(wid), {}))
    assert len(activity.watch_get(wid)["hits"]) == 30                                               # nothing new the 2nd time


# --- Clear log
def test_clear_log_forgets_names_but_keeps_waiting_reviews(cfgdir):
    from app import main
    activity.log("Some.Movie.2024.1080p", "completed", "/data/completed/Incoming/x.mkv", "")
    activity.log("Other.Release", "added", "/data/completed/Extras", "added by hand")
    activity._q("INSERT INTO renames(ts, label, src, dst, subs) VALUES(?,?,?,?,?)", (time.time(), "x", "/a", "/b", "[]"))
    for status in ("pending", "dismissed", "done"):
        activity._q("INSERT INTO reviews(ts, label, hash, kind, reason, items, status) VALUES(?,?,?,?,?,?,?)",
                    (time.time(), status, "", "tv", "", "[]", status))
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    assert TestClient(main.app).post("/api/history/clear").status_code == 401          # needs sign-in
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    r = c.post("/api/history/clear")
    assert r.status_code == 200 and r.json()["removed"] == 4
    assert activity.recent() == [] and activity.renames() == []
    assert {x["status"] for x in activity._q("SELECT status FROM reviews")} == {"pending", "dismissed"}
    import os
    for name in ("scanarr.db", "scanarr.db-wal"):                                      # gone from the files too
        path = os.path.join(str(cfgdir), name)
        if os.path.exists(path):
            with open(path, "rb") as f:
                assert b"Some.Movie.2024" not in f.read(), name
