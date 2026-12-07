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
    text = stack.compose(answers(updater=True))
    d = yaml.safe_load(text)
    assert set(d["services"]) == {"init", "qbittorrent", "scanarr", "updater"}      # nothing else since 1.9
    assert all(":8080" not in p for p in d["services"]["qbittorrent"]["ports"])   # qBit web page not exposed
    assert d["services"]["scanarr"]["image"].endswith(":" + stack.DEFAULTS["version"])
    assert "docker.sock" not in text.split("  scanarr:")[1].split("\n\n")[0]
    assert not any(k.startswith(("SCANARR_JELLYFIN", "SCANARR_TS", "SCANARR_TAILSCALE", "SCANARR_FLARESOLVERR", "SCANARR_PROWLARR"))
                   for k in d["services"]["init"]["environment"])


def test_old_wizard_options_are_ignored(tmp_path):
    """Answers or init settings from before 1.9 (Prowlarr, Jellyfin, Tailscale, FlareSolverr) add nothing."""
    yaml = pytest.importorskip("yaml")
    d = yaml.safe_load(stack.compose(answers(prowlarr=True, jellyfin=True, tailscale=True, tailscale_authkey="tskey-x",
                                             flaresolverr=True)))
    assert not set(d["services"]) & set(stack.RETIRED)
    a = stack.answers_from_env({"SCANARR_JELLYFIN": "1", "SCANARR_TAILSCALE": "1", "SCANARR_TS_KEY": "tskey-x"})
    assert not any(k in a for k in ("jellyfin", "tailscale", "tailscale_authkey", "prowlarr", "flaresolverr"))


def test_repair_forgets_the_stacks_prowlarr(tmp_path, monkeypatch):
    root, data = tmp_path / "cfg", tmp_path / "data"
    monkeypatch.setattr(stack, "_writable_as", lambda d, u, g: True)
    monkeypatch.setattr(stack, "_chown_tree", lambda *a: None)
    stack.init_from_env(str(root), init_env(answers()), str(data))
    assert not (root / "prowlarr").exists()
    sconf = root / "scanarr" / "settings.json"
    s = json.loads(sconf.read_text())
    assert "prowlarr" not in s
    s["prowlarr"] = {"url": "http://prowlarr:9696/prowlarr", "api_key": "old"}   # as a 1.8 stack has it
    sconf.write_text(json.dumps(s))
    stack.init_from_env(str(root), init_env(answers()), str(data))
    assert "prowlarr" not in json.loads(sconf.read_text())


def test_old_settings_lose_prowlarr_on_load():
    cfg = config.load()
    cfg.update(prowlarr={"url": "http://prowlarr:9696", "api_key": "k"}, qbit_search="always",
               temp_subfolders={"prowlarr": "Prowlarr", "qbit": "QBit", "youtube": "YouTube"},
               indexers=[{"name": "TPB", "url": "x", "source": "prowlarr"}, {"name": "Mine", "url": "http://j/api"}])
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    with open(config.SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    got = config.load()
    assert "prowlarr" not in got and "qbit_search" not in got and "prowlarr" not in got["temp_subfolders"]
    assert [i["name"] for i in got["indexers"]] == ["Mine"]


def test_updater_restarts_only_the_apps_the_stack_has():
    from app import agent
    assert agent.services({"prowlarr": None}) == ["qbittorrent", "scanarr"]
    # a rollback to a stack before 1.9 brings its Prowlarr and FlareSolverr back up
    assert agent.services({"prowlarr": "p", "flaresolverr": "f"}) == ["qbittorrent", "prowlarr", "scanarr", "flaresolverr"]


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
    # the qBittorrent key survives a Repair
    assert s2["qbit"]["api_key"] == s["qbit"]["api_key"]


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


class BootQ(FakeQ):
    def version(self):
        return "v5.3.1"

    def search_plugins(self):
        return [{"name": "jackett", "enabled": True}, {"name": "yts", "enabled": True}]

    def plugin_enable(self, name, on):
        self.calls.append(("enable", name, on))

    def ensure_category(self, c):
        pass

    def close(self):
        pass


def test_bootstrap_installs_the_plugins(monkeypatch):
    from app import qbitsearch
    cfg = config.load()
    cfg["stack"] = {"managed": True, "indexers": ["yts", "Knaben", "1337x"], "rev": "r3"}
    config.save(cfg)
    q = BootQ()
    monkeypatch.setattr(bootstrap.QBit, "from_cfg", staticmethod(lambda c: q))
    asked = []

    def install(cfg, qb, names, wait=40):
        asked.append(names)
        return {n: "1.10" for n in names}
    monkeypatch.setattr(qbitsearch, "install_plugins", install)
    assert bootstrap.run(config.load()) is True and q.prefs["max_ratio"] == 0
    assert asked == [["yts", "knaben"]] and config.load()["stack"]["bootstrap_done"]
    assert "YTS 1.10" in bootstrap.report()["indexers"]["msg"] and "turned off 1 other plugin" in bootstrap.report()["indexers"]["msg"]
    assert ("enable", "jackett", False) in q.calls
    q.prefs.clear()
    # once a day: updates (not every cycle)
    updated = []
    monkeypatch.setattr(qbitsearch, "update_plugins", lambda cfg, qb: updated.append(1) or {})
    bootstrap.run(config.load())
    assert updated == [] and asked == [["yts", "knaben"]]      # just installed: not due yet, not installed again
    assert "save_path" not in q.prefs                          # qBit setup isn't repeated (only after a Repair)
    activity.kv_set("plugins_updated", "0")
    bootstrap.run(config.load())
    bootstrap.run(config.load())
    assert updated == [1]


def test_stack_from_1_8_gets_the_plugins_once(monkeypatch):
    """Set up before 1.9 (searched with Prowlarr): bootstrap is done, but the plugins were never installed."""
    from app import qbitsearch
    cfg = config.load()
    cfg["stack"] = {"managed": True, "indexers": ["thepiratebay", "Knaben", "1337x"], "rev": "r1", "bootstrap_done": True}
    config.save(cfg)
    monkeypatch.setattr(bootstrap.QBit, "from_cfg", staticmethod(lambda c: BootQ()))
    asked, fail = [], [True]

    def install(cfg, qb, names, wait=40):
        asked.append(names)
        if fail[0]:
            raise RuntimeError("qBittorrent couldn't download the plugin")
        return {n: "5.00" for n in names}
    monkeypatch.setattr(qbitsearch, "install_plugins", install)
    monkeypatch.setattr(qbitsearch, "update_plugins", lambda cfg, qb: pytest.fail("not the daily update"))
    bootstrap._next["plugins"] = 0
    assert bootstrap.run(config.load()) is True                 # Scanarr keeps working meanwhile
    assert bootstrap.run(config.load()) is True and len(asked) == 1     # retried in 2 minutes, not every cycle
    assert "retrying" in bootstrap.report()["indexers"]["msg"]
    fail[0], bootstrap._next["plugins"] = False, 0
    bootstrap.run(config.load())
    bootstrap.run(config.load())
    assert asked[1:] == [["thepiratebay", "knaben"]]


def test_api_keys_not_logged():
    import logging
    from app import main  # noqa: F401  (sets the levels)
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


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
