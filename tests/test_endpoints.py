"""Testbench: drive the Library the way the web page does - through the HTTP API, with settings exactly as
the server loads them (no folders filled in, qBittorrent asked for them). Catches the class of bug where a
function works in a unit test but not when the page calls it."""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from app import activity, auth, config, folders, library, processor, reorganize

MB = 2 ** 20


@pytest.fixture()
def bench(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "config" / "settings.json"))
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1
    folders.clear()
    root = tmp_path / "data"
    monkeypatch.setattr(folders, "from_qbit", lambda cfg, qb=None: {"completed": str(root / "completed"), "temp": str(root / "temp")})
    monkeypatch.setattr(processor, "refresh_index", lambda cfg=None: None)
    cfg = config.load()
    cfg["approve_moves"] = True
    cfg["tmdb_api_key"] = ""
    cfg["subtitle_languages"] = []
    config.save(cfg)
    from app import main
    monkeypatch.setattr(main, "wake", lambda manual=False: None)
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    yield c, root / "completed"
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1


def mk(p, size=200 * MB, age=3600):
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        f.truncate(size)
    os.utime(p, (time.time() - age,) * 2)


def wait(c, url, key="state"):
    for _ in range(300):
        j = c.get(url).json()
        if j.get(key) != "running":
            return j
        time.sleep(0.02)
    raise AssertionError("still running")


def unsorted_pass():
    processor.unsorted_pass(type("S", (), {"enabled": False})(), type("T", (), {"key": ""})(), folders.attach(config.load()))  # the worker attaches first


def test_full_library_flow_through_the_api(bench):
    c, col = bench
    # a file dropped into Unsorted shows up as Pending (Ask me first: nothing moves by itself)
    mk(col / "Unsorted" / "Charade.1963.720p.BluRay.mkv")
    unsorted_pass()
    v = c.get("/api/library/unsorted").json()
    assert v["approve"] is True and len(v["items"]) == 1
    it = v["items"][0]
    assert it["status"] == "pending" and it["items"][0]["dst_rel"] == "Movies/Charade (1963)/Charade (1963).mkv"
    assert not (col / "Movies").exists()
    # change the title and year, then the file name
    r = c.post(f"/api/library/items/{it['id']}/plan", json={"kind": "movies", "title": "Charade", "year": "1963", "language": "English"})
    assert r.status_code == 200, r.text
    r = c.post(f"/api/library/items/{it['id']}/names", json={"names": ["Movies/English/Charade (1963)/Charade (1963) [Criterion]"]})
    assert r.status_code == 200, r.text
    assert c.get("/api/library/items/%d/matches" % it["id"]).json() == []          # no TMDb key: no list, no error
    # Organize
    r = c.post("/api/library/organize", json={"ids": [it["id"]]})
    assert r.status_code == 200, r.text
    j = wait(c, "/api/library/organize")
    assert j["moved"] == 1 and j["failed"] == [], j
    assert (col / "Movies/English/Charade (1963)/Charade (1963) [Criterion].mkv").exists()
    assert c.get("/api/library/unsorted").json()["items"] == []
    mem = c.get("/api/memory").json()
    assert mem["organized"] == 1 and os.path.exists(mem["path"])
    assert c.get("/api/memory/download").status_code == 200


def test_collection_actions_through_the_api(bench):
    c, col = bench
    mk(col / "Movies" / "Old (1999)" / "Old (1999).mkv")
    for action, body in [("mkdir", {"path": "Movies", "name": "Keep"}),
                         ("rename", {"path": "Movies/Old (1999)/Old (1999).mkv", "name": "Older (1999).mkv"}),
                         ("move", {"paths": ["Movies/Old (1999)"], "dest": "Movies/Keep"}),
                         ("sendback", {"paths": ["Movies/Keep/Old (1999)"], "kind": "movies"}),
                         ("recycle", {"paths": ["Movies/Keep"]})]:
        r = c.post(f"/api/library/fs/{action}", json=body)
        assert r.status_code == 200, f"{action}: {r.status_code} {r.text}"
    assert (col / "Unsorted" / "Old (1999)" / "Older (1999).mkv").exists()
    assert (col / "Recycle" / "Keep").is_dir()
    # errors are clear messages, never a 500
    for action, body in [("rename", {"path": "Movies", "name": "Films"}), ("recycle", {"paths": ["Movies"]}),
                         ("move", {"paths": ["Movies/nope"], "dest": "Movies"}), ("rename", {"path": "../x", "name": "y"}),
                         ("mkdir", {"path": "Movies", "name": "a/b"}), ("sendback", {"paths": ["Movies"], "kind": "zzz"})]:
        r = c.post(f"/api/library/fs/{action}", json=body)
        assert 400 <= r.status_code < 500, f"{action} {body}: {r.status_code} {r.text}"
    # the sent-back item comes back as Returned
    unsorted_pass()
    v = c.get("/api/library/unsorted").json()
    assert [i["status"] for i in v["items"]] == ["returned"]


def test_set_type_nsfw_and_check_collection_through_the_api(bench):
    c, col = bench
    mk(col / "Unsorted" / "Acmeclips.Some.Scene.mp4")
    unsorted_pass()
    it = c.get("/api/library/unsorted").json()["items"][0]
    r = c.post(f"/api/library/items/{it['id']}/plan", json={"kind": "xxx"})
    assert r.status_code == 200, r.text
    it = c.get("/api/library/unsorted").json()["items"][0]
    assert it["nsfw"] and it["items"][0]["dst_rel"].startswith("Extras/")
    # Check Collection finds NSFW in Movies; the fix is applied through Organize
    mk(col / "Movies" / "MylfLabs" / "MylfLabs.mp4")
    assert c.post("/api/library/check").status_code == 200
    for _ in range(300):
        v = c.get("/api/library/unsorted").json()
        if v["check"]["state"] != "running":
            break
        time.sleep(0.02)
    assert v["check"]["state"] == "done", v["check"]
    assert v["fixes"] and v["fixes"][0]["why"] == "Extras in Movies"
    r = c.post("/api/library/organize", json={"ids": [it["id"]], "fixes": [0]})
    assert r.status_code == 200, r.text
    j = wait(c, "/api/library/organize")
    assert j["failed"] == [] and j["moved"] == 2, j
    assert (col / "Extras" / "MylfLabs").is_dir()


def test_bad_requests_are_clear_messages(bench):
    c, _ = bench
    assert c.post("/api/library/organize", json={}).status_code == 400
    assert c.post("/api/library/items/999/plan", json={"kind": "movies"}).status_code == 400
    assert c.post("/api/library/items/999/names", json={"names": ["x"]}).status_code == 400
    assert c.get("/api/library/items/999/matches").status_code == 404
    assert c.post("/api/library/fs/nope", json={}).status_code == 404
    assert TestClient(c.app).get("/api/library/unsorted").status_code == 401          # needs sign-in


def test_every_get_endpoint_answers(bench):
    """Smoke test: every page-load request returns JSON without a server error."""
    c, _ = bench
    for url in ["/api/settings", "/api/health", "/api/library/unsorted", "/api/memory", "/api/renames", "/api/log",
                "/api/watch", "/api/youtube/jobs", "/api/library/organize", "/api/reorganize", "/api/backups", "/api/folders"]:
        r = c.get(url)
        assert r.status_code < 500, f"{url}: {r.status_code} {r.text[:200]}"


def test_page_scripts_parse():
    """The web page's JavaScript has no syntax errors (needs node; skipped without it)."""
    import re
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not installed")
    here = os.path.join(os.path.dirname(__file__), "..", "app", "static")
    for name in ("index.html", "setup.html", "login.html"):
        html = open(os.path.join(here, name), encoding="utf-8").read()
        js = "\n".join(re.findall(r"<script(?![^>]*src)[^>]*>(.*?)</script>", html, re.S))
        r = subprocess.run(["node", "--check", "--input-type=commonjs", "-"], input=js, capture_output=True, text=True)
        assert r.returncode == 0, f"{name}: {r.stderr[:400]}"
