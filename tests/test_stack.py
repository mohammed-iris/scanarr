"""Setup wizard pieces: compose file, init (first run + Repair), bootstrap, disk guard, speed schedule."""
import json
import os

import pytest

from app import activity, bootstrap, config, processor, stack


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "config" / "settings.json"))
    yield


def answers(**kw):
    a = dict(stack.DEFAULTS, username="iris", password="Tango-River-4471-Kite", temp="/srv/t", completed="/srv/c",
             config="/srv/cfg", indexers=["yts"], languages=["en"], torrent_port=51413)
    a.update(kw)
    return a


def init_env(a):
    e = {v: str(a[k]) for k, v in stack.ENV_KEYS.items() if a.get(k) is not None}
    e.update(SCANARR_INDEXERS=",".join(a["indexers"]), SCANARR_LANGUAGES=",".join(a["languages"]),
             SCANARR_TMDB_KEY=a.get("tmdb_api_key", ""))
    return e


def test_compose_is_valid_yaml_and_private(tmp_path):
    yaml = pytest.importorskip("yaml")
    text = stack.compose(answers(jellyfin=True, tailscale=True, tailscale_authkey="tskey-x"))
    d = yaml.safe_load(text)
    assert {"init", "qbittorrent", "prowlarr", "scanarr", "jellyfin", "tailscale"} <= set(d["services"])
    assert "ports" not in d["services"]["prowlarr"]
    assert all(":8080" not in p for p in d["services"]["qbittorrent"]["ports"])   # qBit web page not exposed
    assert d["services"]["scanarr"]["image"].endswith(":" + stack.DEFAULTS["version"])
    assert "docker.sock" not in text.split("  scanarr:")[1].split("\n\n")[0]


def test_init_first_run_then_repair_keeps_your_changes(tmp_path, monkeypatch):
    root, data = tmp_path / "cfg", tmp_path / "data"
    monkeypatch.setattr(stack, "_writable_as", lambda d, u, g: True)
    monkeypatch.setattr(stack, "_chown_tree", lambda *a: None)
    a = answers(tmdb_api_key="first")
    stack.init_from_env(str(root), init_env(a), str(data))
    sconf = root / "scanarr" / "settings.json"
    s = json.loads(sconf.read_text())
    assert s["stack"]["managed"] and s["tmdb_api_key"] == "first"
    # you change things in Scanarr afterwards
    s["tmdb_api_key"] = "changed-in-scanarr"
    s["min_free_gb"] = 7
    sconf.write_text(json.dumps(s))
    # Repair with the same wizard answers: your changes stay, setup is re-applied
    stack.init_from_env(str(root), init_env(a), str(data))
    s2 = json.loads(sconf.read_text())
    assert s2["tmdb_api_key"] == "changed-in-scanarr" and s2["min_free_gb"] == 7
    assert s2["stack"]["rev"] and not s2["stack"]["bootstrap_done"]
    # Repair after changing the key in the wizard: the wizard's new value wins
    stack.init_from_env(str(root), init_env(answers(tmdb_api_key="new-in-wizard")), str(data))
    assert json.loads(sconf.read_text())["tmdb_api_key"] == "new-in-wizard"
    # qBit/Prowlarr keys survive a Repair
    assert s2["qbit"]["api_key"] == s["qbit"]["api_key"] and s2["prowlarr"]["api_key"] == s["prowlarr"]["api_key"]


class FakeQ:
    def __init__(self, free=100 * 2**30):
        self.free, self.prefs, self.calls, self.tags = free, {}, [], {}

    def free_space(self):
        return self.free

    def control(self, action, hashes):
        self.calls.append((action, tuple(hashes)))

    def add_tag(self, h, t):
        self.tags[h] = t

    def remove_tag(self, h, t):
        self.tags.pop(h, None)

    def set_preferences(self, p):
        self.prefs.update(p)


def test_disk_guard_pauses_and_resumes(tmp_path):
    cfg = config.load()
    cfg["disk_guard_gb"] = 10
    q = FakeQ(free=3 * 2**30)
    ts = [{"hash": "a", "state": "downloading", "tags": ""}, {"hash": "b", "state": "stoppedUP", "tags": ""}]
    assert processor.disk_guard_pass(q, cfg, ts) == ["Completed"]
    assert q.calls == [("stop", ("a",))] and q.tags == {"a": processor.DISKFULL_TAG}
    # a little room isn't enough (no flapping) ...
    q.free, q.calls = 12 * 2**30, []
    ts[0].update(state="stoppedDL", tags=processor.DISKFULL_TAG)
    processor.disk_guard_pass(q, cfg, ts)
    assert q.calls == []
    # ... plenty of room resumes exactly the ones Scanarr paused
    q.free = 40 * 2**30
    processor.disk_guard_pass(q, cfg, ts)
    assert q.calls == [("start", ("a",))] and q.tags == {}


def test_bootstrap_waits_for_prowlarr_without_blocking(monkeypatch):
    cfg = config.load()
    cfg["stack"] = {"managed": True, "indexers": ["yts"], "rev": "r1"}
    config.save(cfg)
    cfg = config.load()

    class Q(FakeQ):
        def version(self):
            return "v5.3.1"

        def ensure_category(self, c):
            pass

        def close(self):
            pass

    q = Q()
    monkeypatch.setattr(bootstrap.QBit, "from_cfg", staticmethod(lambda c: q))
    calls = []

    def boom(cfg, wanted):
        calls.append(1)
        raise RuntimeError("Prowlarr has no indexer list yet - it needs internet access to download it")

    monkeypatch.setattr(bootstrap, "prowlarr_indexers", boom)
    bootstrap._next["prowlarr"] = 0
    assert bootstrap.run(cfg) is False and q.prefs["max_ratio"] == 0
    assert bootstrap.run(cfg) is False and len(calls) == 1          # retried later, not every cycle
    assert "internet" in bootstrap.report()["indexers"]["msg"]
    q.prefs.clear()
    bootstrap.run(cfg)
    assert "save_path" not in q.prefs          # qBit setup isn't repeated every cycle (only after a Repair)


def test_gateway_passes_app_cookies_cleanly_and_never_scanarrs(monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from app import auth, main, proxy
    cfg = config.load()
    cfg["auth"]["password"] = "pw-123456789"
    cfg["qbit"]["url"] = "http://qbittorrent:8080"
    cfg["stack"] = {"managed": True}
    config.save(cfg)
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"), headers={"set-cookie": "QBT_SID_8080=new; path=/; HttpOnly"})

    monkeypatch.setitem(proxy._client, "c", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    c = TestClient(main.app)
    tok = auth.make_token(config.load()["auth"])
    r = c.get("/qbit/images/x.svg", headers={"cookie": f"{auth.COOKIE}={tok}; QBT_SID_8080=abc; other=1",
                                             "origin": "http://nas:9797", "referer": "http://nas:9797/qbit/"})
    assert r.status_code == 200 and r.text == "ok"
    h = seen[-1].headers
    assert h["cookie"] == "QBT_SID_8080=abc; other=1"          # no leading space, no Scanarr session
    assert h["origin"] == "http://qbittorrent:8080"           # qBit's CSRF check passes
    assert "path=/qbit/" in r.headers["set-cookie"]
    assert c.get("/qbit/", headers={"cookie": "QBT_SID_8080=abc"}, follow_redirects=False).status_code in (302, 303, 307, 401)


def test_prowlarr_still_starting_is_retried_soon(monkeypatch):
    import httpx
    import time
    cfg = config.load()
    cfg["stack"] = {"managed": True, "indexers": ["yts"], "rev": "r2"}
    config.save(cfg)

    class Q(FakeQ):
        def version(self):
            return "v5.3.1"

        def ensure_category(self, c):
            pass

        def close(self):
            pass

    monkeypatch.setattr(bootstrap.QBit, "from_cfg", staticmethod(lambda c: Q()))

    def down(cfg, wanted):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(bootstrap, "prowlarr_indexers", down)
    bootstrap._next["prowlarr"] = 0
    bootstrap.run(config.load())
    assert bootstrap._next["prowlarr"] - time.time() <= bootstrap.STARTING_RETRY + 1
    assert "starting" in bootstrap.report()["indexers"]["msg"]


def test_api_keys_not_logged():
    import logging
    from app import main  # noqa: F401  (sets the levels)
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


def test_flaresolverr_wired_into_prowlarr(monkeypatch):
    import json as _json
    import httpx
    cfg = config.load()
    cfg["stack"] = {"managed": True, "flaresolverr": True}
    cfg["prowlarr"] = {"url": "http://prowlarr:9696/prowlarr", "api_key": "K"}
    st = {"tags": [{"id": 1, "label": "other"}], "proxies": [], "puts": [],
          "indexers": [{"id": 5, "name": "1337x", "tags": [1]}, {"id": 6, "name": "YTS", "tags": []}]}

    def handler(req):
        assert req.headers["X-Api-Key"] == "K"
        path, m = req.url.path.replace("/prowlarr/api/v1", ""), req.method
        if path == "/tag" and m == "GET":
            return httpx.Response(200, json=st["tags"])
        if path == "/tag" and m == "POST":
            st["tags"].append({"id": 2, "label": _json.loads(req.content)["label"]})
            return httpx.Response(201, json=st["tags"][-1])
        if path == "/indexerproxy" and m == "GET":
            return httpx.Response(200, json=st["proxies"])
        if path == "/indexerproxy/schema":
            return httpx.Response(200, json=[{"implementation": "Http", "fields": []}, {"implementation": "FlareSolverr",
                                  "fields": [{"name": "host", "value": "http://localhost:8191/"}, {"name": "requestTimeout", "value": 60}]}])
        if path == "/indexerproxy" and m == "POST":
            st["proxies"].append(_json.loads(req.content))
            return httpx.Response(201, json=st["proxies"][-1])
        if path == "/indexer" and m == "GET":
            return httpx.Response(200, json=st["indexers"])
        if path.startswith("/indexer/") and m == "PUT":
            body = _json.loads(req.content)
            st["puts"].append(body)
            next(i for i in st["indexers"] if i["id"] == body["id"])["tags"] = body["tags"]
            return httpx.Response(202, json=body)
        return httpx.Response(404)
    real = httpx.Client
    monkeypatch.setattr(bootstrap.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    assert bootstrap.flaresolverr_sync(cfg, force=True) == 2
    px = st["proxies"][0]
    assert px["name"] == "FlareSolverr" and px["tags"] == [2]
    assert {f["name"]: f["value"] for f in px["fields"]}["host"] == "http://flaresolverr:8191/"
    assert [i["tags"] for i in st["indexers"]] == [[1, 2], [2]]
    # again: nothing to do (no duplicate proxy, no extra updates); throttled unless forced
    assert bootstrap.flaresolverr_sync(cfg) is None
    assert bootstrap.flaresolverr_sync(cfg, force=True) == 0 and len(st["proxies"]) == 1 and len(st["puts"]) == 2
    # not chosen in the wizard: never touches Prowlarr
    cfg["stack"]["flaresolverr"] = False
    assert bootstrap.flaresolverr_sync(cfg, force=True) is None


def test_compose_optional_flaresolverr_and_tailscale_https(tmp_path):
    import yaml
    a = {"username": "admin", "password": "x" * 12, "temp": "/t", "completed": "/c", "config": "/cfg"}
    y = yaml.safe_load(stack.compose(a))
    assert "flaresolverr" not in y["services"] and "tailscale" not in y["services"]
    y = yaml.safe_load(stack.compose({**a, "flaresolverr": True, "tailscale": True, "tailscale_authkey": "tskey-x",
                                      "tailscale_https": True}))
    fs = y["services"]["flaresolverr"]
    assert fs["image"] == stack.FLARESOLVERR_IMAGE and "ports" not in fs
    assert y["services"]["tailscale"]["environment"]["TS_SERVE_CONFIG"] == "/var/lib/tailscale/serve.json"
    env = y["services"]["init"]["environment"]
    back = stack.answers_from_env({k: str(v) for k, v in env.items()})
    assert back["flaresolverr"] and back["tailscale_https"]
    # the init container writes the serve config: tailnet-only HTTPS to Scanarr
    root, data = tmp_path / "root", tmp_path / "data"
    stack.init_from_env(str(root), {k: str(v) for k, v in env.items()} | {"PUID": str(os.getuid()), "PGID": str(os.getgid())},
                        str(data))
    serve = __import__("json").load(open(root / "tailscale" / "serve.json"))
    assert serve["Web"]["${TS_CERT_DOMAIN}:443"]["Handlers"]["/"]["Proxy"] == "http://127.0.0.1:9797"
    assert serve["AllowFunnel"] == {"${TS_CERT_DOMAIN}:443": False}
    s = __import__("json").load(open(root / "scanarr" / "settings.json"))["stack"]
    assert s["flaresolverr"] and s["tailscale_https"]


def test_wizard_suggestions_from_setup_script(monkeypatch):
    from app import setup_app
    monkeypatch.setenv("SCANARR_TEMP", r"C:\My Data\Docker\Temp")
    monkeypatch.setenv("SCANARR_COMPLETED", r"C:\My Data\Docker\Completed")
    monkeypatch.setenv("SCANARR_CONFIG", r"C:\My Data\Docker\Config")
    s = setup_app.suggestions("windows")
    assert s == {"temp": r"C:\My Data\Docker\Temp", "completed": r"C:\My Data\Docker\Completed", "config": r"C:\My Data\Docker\Config"}
    assert setup_app.path_format_problem(s["temp"], "windows") is None
    monkeypatch.delenv("SCANARR_CONFIG")
    assert setup_app.suggestions("windows")["temp"] == "C:\\Scanarr\\temp"


def test_compose_quotes_paths_with_spaces():
    from app import setup_app
    assert setup_app.engine_path(r"C:\My Data\Docker\Temp").endswith("/c/My Data/Docker/Temp")
