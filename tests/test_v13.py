"""1.3: library badge + grouping in search, the Files browser, and "ready" notifications."""
import os

import pytest

from app import activity, config, folders, main, processor


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "config" / "settings.json"))
    comp = tmp_path / "completed"
    comp.mkdir()
    monkeypatch.setattr(folders, "from_qbit", lambda cfg, **kw: {"completed": str(comp), "temp": str(tmp_path / "temp")})
    return comp


def client():
    from fastapi.testclient import TestClient
    from app import auth
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    assert c.post("/api/login", json={"username": a["username"], "password": a["password"]}).status_code == 200
    return c


def test_search_results_get_group_and_library_flag(env):
    owned = env / "Movies" / "Inception (2010)" / "Inception (2010).mkv"
    owned.parent.mkdir(parents=True)
    owned.write_bytes(b"x")
    activity.library_add(str(owned))
    res = [{"title": "Inception.2010.1080p.BluRay.x264", "kind": "movies"},
           {"title": "Inception (2010) 2160p UHD", "kind": "movies"},
           {"title": "Dune.Part.Two.2024.1080p", "kind": "movies"},
           {"title": "Some.Album.FLAC", "kind": "audio"}]
    main._mark_library(res, config.load())
    assert res[0]["group"] == res[1]["group"] == "movies:inception (2010)"
    assert res[0]["in_library"] and res[1]["in_library"]
    assert res[2]["group"] != res[0]["group"] and not res[2]["in_library"]
    assert "group" not in res[3] and "in_library" not in res[3]   # only movies/TV are grouped


def test_browse_lists_folder_and_stays_inside_completed(env):
    (env / "TV" / "Silo" / "Season 03").mkdir(parents=True)
    (env / "TV" / "Silo" / "notes.txt").write_text("hi")
    c = client()
    d = c.get("/api/browse", params={"path": "TV/Silo"}).json()
    assert [i["name"] for i in d["items"]] == ["Season 03", "notes.txt"]   # folders first
    assert d["items"][0]["dir"] and d["items"][1]["size"] == 2 and d["path"] == "TV/Silo"
    assert c.get("/api/browse", params={"path": "../.."}).status_code == 400
    assert c.get("/api/browse", params={"path": "TV/Nope"}).status_code == 404


@pytest.mark.parametrize("host,rel,expected", [
    (r"\\UGREEN-NAS\Media", "TV/Silo", r"\\UGREEN-NAS\Media\TV\Silo"),
    ("C:\\My Data\\Completed\\", "Movies", "C:\\My Data\\Completed\\Movies"),
    ("/volume1/Media", "TV/Silo", "/volume1/Media/TV/Silo"),
    (r"\\UGREEN-NAS\Media", "", r"\\UGREEN-NAS\Media"),
])
def test_host_path(host, rel, expected):
    assert main._host_path({"host_path": host}, rel) == expected


def test_ready_notification(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(processor, "_notify", lambda cfg, title, msg, tags: sent.append((title, msg)))
    v = tmp_path / "Inception (2010).mkv"
    v.write_bytes(b"x")
    (tmp_path / "Inception (2010).en.srt").write_text("1")
    cfg = {**config.load(), "subtitle_languages": ["en", "ml"]}
    processor._notify_done(cfg, "Inception.2010.1080p", [str(v)])
    assert sent == [("Ready: Inception (2010)", "subs EN")]
    sent.clear()
    processor._notify_done({**cfg, "notify_done": False}, "x", [str(v)])
    assert sent == []


def test_health_reports_version(monkeypatch):
    from app.version import __version__
    main._health_cache.update(ts=0, val=None)
    d = client().get("/api/health").json()
    assert d["version"] == __version__
