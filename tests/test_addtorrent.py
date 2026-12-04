"""Adding torrents by hand (file / magnet / phone share) and the TMDb + OpenSubtitles test buttons."""
import base64
import hashlib

import httpx
import pytest


@pytest.fixture(autouse=True)
def cfgdir(tmp_path, monkeypatch):
    from app import config, main
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    main._fails.clear()


def client():
    from fastapi.testclient import TestClient
    from app import auth, main
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    assert c.post("/api/login", json={"username": a["username"], "password": a["password"]}).status_code == 200
    return c


def benc(v):
    if isinstance(v, int):
        return b"i%de" % v
    if isinstance(v, str):
        v = v.encode()
    if isinstance(v, bytes):
        return b"%d:%s" % (len(v), v)
    if isinstance(v, list):
        return b"l" + b"".join(benc(x) for x in v) + b"e"
    return b"d" + b"".join(benc(k) + benc(v[k]) for k in sorted(v)) + b"e"


def torrent(name, files=None, length=None):
    info = {"name": name, "piece length": 16384, "pieces": b"x" * 20}
    if files:
        info["files"] = [{"path": p.split("/"), "length": n} for p, n in files]
    else:
        info["length"] = length
    return benc({"announce": "http://t/announce", "info": info}), hashlib.sha1(benc(info)).hexdigest()


def test_read_torrent_multi_file():
    from app.addtorrent import read_torrent
    data, h = torrent("Show.S01.1080p", [("Show.S01E01.mkv", 900 * 2**20), ("Show.S01E02.mkv", 800 * 2**20),
                                          ("Subs/en.srt", 1000)])
    t = read_torrent(data)
    assert t["name"] == "Show.S01.1080p" and t["infohash"] == h
    assert t["size"] == 1700 * 2**20 + 1000
    assert t["files"][2]["name"] == "Show.S01.1080p/Subs/en.srt"


@pytest.mark.parametrize("bad", [b"", b"hello", b"d4:infoi1ee", b"d4:info5:abce", b"l" * 200 + b"e" * 200])
def test_read_torrent_rejects_junk(bad):
    from app.addtorrent import BadTorrent, read_torrent
    with pytest.raises(BadTorrent):
        read_torrent(bad)


def test_read_magnet():
    from app.addtorrent import BadTorrent, read_magnet
    m = read_magnet("magnet:?xt=urn:btih:" + "A" * 40 + "&dn=Inception.2010.1080p.BluRay&xl=2147483648")
    assert m == {"name": "Inception.2010.1080p.BluRay", "size": 2 * 1024**3, "files": [], "infohash": "a" * 40}
    b32 = base64.b32encode(bytes.fromhex("ab" * 20)).decode()
    assert read_magnet(f"magnet:?xt=urn:btih:{b32}")["infohash"] == "ab" * 20
    with pytest.raises(BadTorrent):
        read_magnet("magnet:?dn=nohash")


@pytest.mark.parametrize("name,files,kind", [
    ("Inception.2010.1080p.BluRay.x264", [], "movies"),
    ("Breaking.Bad.S01E01.720p", [], "tv"),
    ("Some Show Season 2", [("a/Show.S02E01.mkv", 500 * 2**20), ("a/Show.S02E02.mkv", 500 * 2**20)], "tv"),
    ("Great Album", [("x/01.flac", 30 * 2**20), ("x/cover.jpg", 2**20)], "audio"),
    ("A Book Pack", [("b/a.epub", 2**20), ("b/c.pdf", 2**20)], "books"),
    ("SomeApp 3.2", [("s/setup.exe", 80 * 2**20), ("s/readme.txt", 100)], "software"),
    ("random stuff", [("r/a.bin", 100)], "other"),
])
def test_guess_kind(name, files, kind):
    from app.addtorrent import guess_kind
    assert guess_kind(name, [{"name": n, "size": s} for n, s in files]) == kind


def test_find_link_in_shared_text():
    from app.addtorrent import find_link
    mag = "magnet:?xt=urn:btih:" + "c" * 40 + "&dn=X"
    assert find_link("", f"Check this out {mag} cool", "Title") == mag
    assert find_link("https://site/x.torrent", "", "") == "https://site/x.torrent"
    assert find_link("", "nothing here", "") is None


class FakeQ:
    def __init__(self, sent):
        self.sent = sent

    def add(self, url, cat, savepath=None, download_path=None, torrent=None):
        self.sent.update(url=url, cat=cat, savepath=savepath, torrent=torrent)

    def free_space(self):
        return 10 ** 13

    def close(self):
        pass


@pytest.fixture
def sent(monkeypatch):
    from app import config, main
    out = {}

    def cf():
        c = config.load()
        c["folders"] = {"completed": "/data/c", "temp": "/data/t"}
        return c
    monkeypatch.setattr(main, "_qb", lambda: FakeQ(out))
    monkeypatch.setattr(main, "_cfg_with_folders", cf)
    monkeypatch.setattr(main.processor, "free_bytes", lambda p: 10 ** 13)
    return out


def test_add_torrent_file(sent):
    data, _ = torrent("Some.Movie.2021.1080p.mkv", length=2 * 1024**3)
    c = client()
    b64 = base64.b64encode(data).decode()
    d = c.post("/api/add/inspect", json={"torrent": b64, "filename": "x.torrent"}).json()
    assert d["name"] == "Some.Movie.2021.1080p.mkv" and d["kind"] == "movies" and d["size"] == 2 * 1024**3
    r = c.post("/api/add", json={"torrent": b64, "filename": "../x.torrent", "kind": "movies"})
    assert r.status_code == 200, r.text
    assert sent["url"] is None and sent["torrent"] == ("x.torrent", data)
    assert sent["savepath"].replace("\\", "/") == "/data/c/Unsorted"


def test_add_magnet_and_space_check(sent, monkeypatch):
    from app import main
    c = client()
    mag = "magnet:?xt=urn:btih:" + "d" * 40 + "&dn=Album&xl=" + str(50 * 1024**3)
    assert c.post("/api/add", json={"magnet": mag, "kind": "audio"}).status_code == 200
    assert sent["url"] == mag and sent["torrent"] is None and sent["savepath"].endswith("Audio")
    monkeypatch.setattr(main.processor, "free_bytes", lambda p: 10 * 1024**3)
    r = c.post("/api/add", json={"magnet": mag, "kind": "audio"})
    assert r.status_code == 409
    assert c.post("/api/add", json={"magnet": mag, "kind": "audio", "force": True}).status_code == 200
    assert c.post("/api/add", json={"magnet": "not a link"}).status_code == 400
    assert c.post("/api/add", json={"torrent": base64.b64encode(b"junk").decode()}).status_code == 400


def test_share_redirects_to_add_dialog_and_survives_login():
    from fastapi.testclient import TestClient
    from app import main
    mag = "magnet:?xt=urn:btih:" + "e" * 40
    anon = TestClient(main.app)
    r = anon.get("/share", params={"text": mag}, follow_redirects=False)
    assert r.status_code in (302, 303, 307) and r.headers["location"].startswith("/login?next=%2Fshare%3F")
    r = client().get("/share", params={"text": "look " + mag, "title": "t"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/?add=magnet%3A%3Fxt%3Durn%3Abtih%3Aeee")
    r = client().get("/share", params={"text": "no link"}, follow_redirects=False)
    assert r.headers["location"] == "/?add=none"


def mock_httpx(monkeypatch, module, handler):
    real = httpx.Client
    monkeypatch.setattr(module.httpx, "get", lambda url, **kw: real(transport=httpx.MockTransport(handler)).get(url, **kw))


def test_test_tmdb(monkeypatch):
    from app import config, naming
    cfg = config.load()
    cfg["tmdb_api_key"] = "good"
    config.save(cfg)

    def handler(req):
        if req.url.params.get("api_key") != "good":
            return httpx.Response(401, json={})
        return httpx.Response(200, json={"results": [{"title": "Inception", "release_date": "2010-07-15"}]})
    mock_httpx(monkeypatch, naming, handler)
    c = client()
    r = c.post("/api/test/tmdb")
    assert r.status_code == 200 and "Inception (2010)" in r.json()["message"]
    cfg = config.load()  # login was added to the settings meanwhile
    cfg["tmdb_api_key"] = "bad"
    config.save(cfg)
    r = c.post("/api/test/tmdb")
    assert r.status_code == 400 and "rejected" in r.json()["detail"]


def test_test_opensubtitles(monkeypatch):
    from app import config, subtitles
    subtitles._SESSIONS.clear()
    cfg = config.load()
    cfg["opensubtitles"] = {"api_key": "K", "username": "u", "password": "p"}
    config.save(cfg)

    def handler(req):
        if req.url.path.endswith("/login"):
            import json
            ok = json.loads(req.content) == {"username": "u", "password": "p"}
            return httpx.Response(200, json={"token": "T", "base_url": "api.opensubtitles.com"}) if ok \
                else httpx.Response(401, json={})
        if req.url.path.endswith("/infos/user"):
            return httpx.Response(200, json={"data": {"remaining_downloads": 17}})
        return httpx.Response(404)
    real = httpx.Client
    monkeypatch.setattr(subtitles.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    c = client()
    r = c.post("/api/test/opensubtitles")
    assert r.status_code == 200 and "17 downloads left" in r.json()["message"]
    cfg = config.load()
    cfg["opensubtitles"]["password"] = "wrong"
    config.save(cfg)
    r = c.post("/api/test/opensubtitles")
    assert r.status_code == 400 and "username or password" in r.json()["detail"]


class FakeQbPrefs:
    def __init__(self, store):
        self.s = store

    def preferences(self):
        return dict(self.s["prefs"])

    def set_preferences(self, p):
        self.s["prefs"].update(p)
        self.s["sets"].append(p)

    def speed_limits_mode(self):
        return self.s["mode"]

    def toggle_speed_limits_mode(self):
        self.s["mode"] ^= 1

    def close(self):
        pass


def test_qbit_options_read_and_save(monkeypatch):
    from app import main
    store = {"mode": 0, "sets": [], "prefs": {
        "up_limit": 51200, "dl_limit": 0, "alt_up_limit": 10240, "alt_dl_limit": 10240,
        "scheduler_enabled": False, "schedule_from_hour": 8, "schedule_from_min": 0, "schedule_to_hour": 20,
        "schedule_to_min": 0, "scheduler_days": 0, "listen_port": 51413, "queueing_enabled": True,
        "max_active_downloads": 3, "max_active_uploads": 3, "max_active_torrents": 5,
        "max_ratio_enabled": False, "max_ratio": -1, "max_seeding_time_enabled": False, "max_seeding_time": -1,
        "max_ratio_act": 0}}
    monkeypatch.setattr(main, "_qb", lambda: FakeQbPrefs(store))
    c = client()
    o = c.get("/api/qbit/options").json()
    assert o["up_kbps"] == 50 and o["alt_dl_kbps"] == 10 and o["schedule_from"] == "08:00" and o["port"] == 51413
    o.update(dl_kbps=5000, schedule=True, schedule_from="18:30", schedule_days=1, ratio_on=True, ratio=1.5,
             port=40000, alt_now=True)
    r = c.post("/api/qbit/options", json=o)
    assert r.status_code == 200, r.text
    p = store["prefs"]
    assert p["dl_limit"] == 5000 * 1024 and p["scheduler_enabled"] and (p["schedule_from_hour"], p["schedule_from_min"]) == (18, 30)
    assert p["scheduler_days"] == 1 and p["max_ratio"] == 1.5 and p["listen_port"] == 40000 and store["mode"] == 1
    assert r.json()["alt_now"] is True
    assert c.post("/api/qbit/options", json={**o, "schedule_to": "25:00"}).status_code == 400
    assert c.post("/api/qbit/options", json={**o, "up_kbps": "lots"}).status_code == 400
    assert c.post("/api/qbit/alt-speed", json={"on": False}).json() == {"alt_now": False}


def test_qbit_port_not_changed_on_wizard_stacks(monkeypatch):
    """Docker publishes the wizard's torrent port: changing it in qBit would cut peers off."""
    from app import config, main
    cfg = config.load()
    cfg.setdefault("stack", {})["managed"] = True
    config.save(cfg)
    store = {"mode": 0, "sets": [], "prefs": {"listen_port": 50123}}
    monkeypatch.setattr(main, "_qb", lambda: FakeQbPrefs(store))
    c = client()
    body = {"up_kbps": 50, "dl_kbps": 0, "alt_up_kbps": 10, "alt_dl_kbps": 10, "schedule": False,
            "schedule_from": "08:00", "schedule_to": "20:00", "schedule_days": 0, "queueing": True,
            "max_downloads": 3, "max_uploads": 3, "max_torrents": 5, "ratio_on": False, "ratio": -1,
            "seed_time_on": False, "seed_minutes": -1, "seed_action": 0, "port": 40000}
    r = c.post("/api/qbit/options", json=body)
    assert r.status_code == 200 and r.json()["port_locked"] is True
    assert store["prefs"]["listen_port"] == 50123 and "listen_port" not in store["sets"][0]
