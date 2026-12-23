"""Security and resilience: each test is a problem that existed before 1.9.6."""
import io
import json
import os
import stat
import subprocess
import sys
import zipfile

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from app import __main__ as cli
from app import activity, agent, auth, backups, config, folders, main, setup_app, stack, subtitles, youtube


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "config" / "settings.json"))
    monkeypatch.delenv("SCANARR_USERNAME", raising=False)
    monkeypatch.delenv("SCANARR_PASSWORD", raising=False)
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1
    folders.clear()
    main._fails.clear()
    monkeypatch.setattr(main, "wake", lambda manual=False: None)
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    yield TestClient(main.app, raise_server_exceptions=False)
    main._fails.clear()
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1


def sign_in(c):
    c.cookies.set(auth.COOKIE, auth.make_token(auth.ensure(announce=False)))
    return c


# ---------------------------------------------------------------- login
def test_password_changed_in_settings_survives_the_compose_login(app, monkeypatch):
    monkeypatch.setenv("SCANARR_USERNAME", "iris")
    monkeypatch.setenv("SCANARR_PASSWORD", "From-Compose-1")
    c = sign_in(app)
    s = c.get("/api/settings").json()
    assert "secret" not in s["auth"] and "env_applied" not in s["auth"]
    s["auth"]["password"] = "Chosen-In-Settings-2"
    assert c.post("/api/settings", json=s).status_code == 200
    assert c.get("/api/settings").status_code == 200, "still signed in after changing the password"
    auth.ensure(announce=False)                                     # restart
    assert auth.check_login("iris", "Chosen-In-Settings-2")
    assert not auth.check_login("iris", "From-Compose-1")


def test_a_new_compose_login_or_a_repair_still_resets_the_login(app, monkeypatch):
    monkeypatch.setenv("SCANARR_PASSWORD", "From-Compose-1")
    auth.ensure(announce=False)
    cfg = config.load()
    cfg["auth"]["password"] = "Forgotten"
    config.save(cfg)
    monkeypatch.setenv("SCANARR_PASSWORD", "From-Compose-2")
    auth.ensure(announce=False)
    assert auth.check_login("admin", "From-Compose-2")
    cfg = config.load()
    cfg["auth"]["password"] = "Forgotten"
    cfg["stack"] = {"rev": "repaired"}
    config.save(cfg)
    auth.ensure(announce=False)
    assert auth.check_login("admin", "From-Compose-2")


def test_wrong_passwords_are_limited(app):
    auth.ensure(announce=False)
    codes = [app.post("/api/login", json={"username": "admin", "password": "no"}).status_code for _ in range(7)]
    assert codes == [401] * 5 + [429] * 2


def test_the_limit_cannot_be_dodged_with_a_forwarded_address(monkeypatch):
    monkeypatch.delenv("SCANARR_TRUSTED_PROXIES", raising=False)
    assert "*" not in cli.trusted_proxies()
    monkeypatch.setenv("SCANARR_TRUSTED_PROXIES", "192.168.1.5")
    assert cli.trusted_proxies() == "192.168.1.5"


def test_parallel_attempts_count_before_they_are_checked():
    main._fails.clear()
    assert [main._login_attempt("ip", 100.0) for _ in range(6)] == [True] * 5 + [False]
    assert main._login_attempt("ip", 100.0 + main.FAIL_WINDOW)
    main._fails.clear()


def test_pages_carry_security_headers(app):
    r = app.get("/login")
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_files_with_secrets_are_private(app):
    auth.ensure(announce=False)
    name = backups.daily(config.load())
    for p in (config.SETTINGS_FILE, os.path.join(backups.folder(), name)):
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600, p


# ---------------------------------------------------------------- settings, backups, errors
def test_settings_left_out_are_kept(app):
    c = sign_in(app)
    cfg = config.load()
    cfg.update(tmdb_api_key="k", stack={"managed": True})
    config.save(cfg)
    assert c.post("/api/settings", json={"poll_seconds": 45}).status_code == 200
    now = config.load()
    assert (now["poll_seconds"], now["tmdb_api_key"], now["stack"]) == (45, "k", {"managed": True})


@pytest.mark.parametrize("bad", ["[]", "5", '{"auth": 5}', '{"qbit": []}'])
def test_a_damaged_backup_changes_nothing(app, bad):
    c = sign_in(app)
    before = config.load()
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("settings.json", bad)
    assert c.post("/api/restore", content=b.getvalue()).status_code == 400
    assert config.load() == before


def test_a_backup_with_a_damaged_database_changes_nothing(app):
    c = sign_in(app)
    before = config.load()
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("settings.json", json.dumps({"poll_seconds": 99}))
        z.writestr("scanarr.db", b"SQLite format 3\x00" + b"\xff" * 5000)
    assert c.post("/api/restore", content=b.getvalue()).status_code == 400
    assert config.load() == before


@pytest.mark.parametrize("url,body", [
    ("/api/send", {}), ("/api/downloads/delete", {"hashes": ["all"]}), ("/api/downloads/start", {"hashes": 5}),
    ("/api/library/organize", {"ids": ["x"]}), ("/api/add", {"magnet": 5}), ("/api/youtube/add", {"items": 5}),
    ("/api/watch", {"query": 5}), ("/api/settings", {"auth": 5})])
def test_bad_requests_get_a_message(app, url, body):
    r = sign_in(app).post(url, json=body)
    assert r.status_code == 400 and r.json()["detail"]


def test_qbittorrent_offline_is_a_clear_message(app):
    cfg = config.load()
    cfg["qbit"]["url"] = "http://127.0.0.1:9"
    config.save(cfg)
    for call in (lambda c: c.get("/api/qbit/plugins"), lambda c: c.post("/api/folders/refresh"),
                 lambda c: c.post("/api/peek/" + "a" * 40 + "/cancel")):
        r = call(sign_in(app))
        assert r.status_code == 502 and "qBittorrent" in r.json()["detail"]


def test_names_from_strangers_are_not_formulas(app):
    activity.add_rename("=cmd|' /C calc'!A0", "/x/a.mkv", "/x/b.mkv", [])
    assert "\"'=cmd" in sign_in(app).get("/api/renames.csv").text or ",'=cmd" in app.get("/api/renames.csv").text


# ---------------------------------------------------------------- setup wizard and updater
ANSWERS = {"username": "iris", "password": "Pa$$word-1x$HOME", "temp": "/a/$t", "completed": "/a/c", "config": "/a/cfg"}


def test_dollar_signs_reach_the_containers_unchanged():
    text = stack.compose(ANSWERS)
    env = yaml.safe_load(text)["services"]["scanarr"]["environment"]
    assert env["SCANARR_PASSWORD"].replace("$$", "$") == ANSWERS["password"]
    assert "$" not in env["SCANARR_PASSWORD"].replace("$$", "")
    assert agent.mounts(text)["temp"] == "/a/$t"
    assert agent.mounts(agent.set_mounts(text, temp="/b/$x"))["temp"] == "/b/$x"


def test_the_private_network_never_overlaps_another(monkeypatch):
    def docker(*a, **k):
        return (0, "id1", "") if a[1] == "ls" else (0, "other|172.31.0.0/16 fd00::/64 ", "")
    monkeypatch.setattr(setup_app, "docker", docker)
    assert setup_app.free_subnet() == "10.197.97.0/24"


def test_config_cannot_live_in_temp():
    a = {**stack.DEFAULTS, **ANSWERS, "torrent_port": 50001, "config": "/a/$t/config"}
    assert "Config can't be inside Temp." in setup_app.validate_all(a, "linux")


# ---------------------------------------------------------------- downloads
def test_an_error_page_is_never_a_subtitle(monkeypatch):
    o = subtitles.OpenSubtitles("key")
    monkeypatch.setattr(o.c, "post", lambda *a, **k: httpx.Response(200, json={"link": "http://x/s.srt"},
                                                                    request=httpx.Request("POST", "http://x")))
    for r in (httpx.Response(503, content=b"<html>busy</html>"), httpx.Response(200, content=b"  ")):
        monkeypatch.setattr(subtitles.httpx, "get", lambda *a, _r=r, **k: _r)
        with pytest.raises(RuntimeError, match="OpenSubtitles"):
            o.download(1)


def test_a_youtube_video_that_could_not_be_filed_is_downloaded_again(app, tmp_path, monkeypatch):
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    fake = ("import sys; w=sys.argv[1]; open(w+'/v.mkv','w').write('x'); "
            "open(sys.argv[2],'a').write('youtube abcdefghijk\\n'); print('SCANARRFILE|'+w+'/v.mkv')")
    monkeypatch.setattr(youtube, "build_args", lambda job, cfg, w: [w])
    monkeypatch.setattr(youtube, "_cmd", lambda a: [sys.executable, "-c", fake, a[0], youtube.archive_file()])
    monkeypatch.setattr(youtube, "finish", lambda *a: (_ for _ in ()).throw(OSError("disk not connected")))
    with open(youtube.archive_file(), "w") as f:
        f.write("youtube other123456\n")
    jid = activity.yt_add("https://youtu.be/abcdefghijk", "video", {}, video_id="abcdefghijk")
    youtube._run(activity.yt_get(jid), {**config.load(), "folders": {"temp": str(tmp_path), "completed": str(tmp_path)}})
    assert activity.yt_get(jid)["status"] == "queued"
    assert youtube.archived_ids() == {"other123456"}


def test_page_scripts_parse():
    """Every inline script of every page (a typo there is a blank app)."""
    import shutil
    if not shutil.which("node"):
        pytest.skip("node not installed")
    for page in ("index.html", "setup.html", "login.html"):
        html = open(os.path.join(main.STATIC, page), encoding="utf-8").read()
        for part in html.split("<script>")[1:]:
            js = part.split("</script>")[0]
            r = subprocess.run(["node", "--check", "-"], input=js, capture_output=True, text=True)
            assert r.returncode == 0, f"{page}: {r.stderr[:300]}"
