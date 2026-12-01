"""Changing Temp / Collection from Scanarr (through the updater), and the Collection name."""
import pytest
from fastapi.testclient import TestClient

from app import agent, auth, config, setup_app, stack
from tests.test_stack import answers


def nas_compose(**kw):
    return stack.compose(answers(jellyfin=True, updater=True, temp="/volume2/scanarr/temp",
                                 completed="/volume1/media", config="/volume2/docker/scanarr", **kw))


def test_reads_the_three_folders():
    assert agent.mounts(nas_compose()) == {"temp": "/volume2/scanarr/temp", "completed": "/volume1/media",
                                          "config": "/volume2/docker/scanarr"}


def test_changes_collection_everywhere_it_is_used():
    yaml = pytest.importorskip("yaml")
    new = agent.set_mounts(nas_compose(), completed="/volume1/My Collection")
    d = yaml.safe_load(new)
    for svc in ("init", "qbittorrent", "scanarr"):
        assert "/volume1/My Collection:/data/completed" in d["services"][svc]["volumes"]
        assert "/volume2/scanarr/temp:/data/temp" in d["services"][svc]["volumes"]       # Temp untouched
    assert "/volume1/My Collection:/media:ro" in d["services"]["jellyfin"]["volumes"]
    assert agent.mounts(new)["config"] == "/volume2/docker/scanarr"                      # Config untouched


def test_windows_engine_paths_round_trip():
    text = stack.compose(answers(updater=True, temp="/run/desktop/mnt/host/c/My Data/Temp",
                                 completed="/run/desktop/mnt/host/c/My Data/Completed", config="/run/desktop/mnt/host/c/My Data/Config"))
    new = agent.set_mounts(text, temp="/run/desktop/mnt/host/d/Temp")
    assert agent.mounts(new)["temp"] == "/run/desktop/mnt/host/d/Temp"
    assert setup_app._display_path(agent.mounts(new)["completed"]) == "C:\\My Data\\Completed"


@pytest.fixture()
def stackdir(tmp_path, monkeypatch):
    path = tmp_path / "compose.yml"
    path.write_text(nas_compose())
    monkeypatch.setattr(agent, "COMPOSE", str(path))
    setup_app._platform.clear()
    setup_app._platform.update(kind="nas", desktop_prefix="")
    agent.JOB.update(running=False, steps=[], ok=None)
    calls = []
    monkeypatch.setattr(agent, "compose", lambda *a, **k: calls.append(a) or (0, "", ""))
    monkeypatch.setattr(agent, "healthy", lambda *a, **k: True)
    yield path, calls
    setup_app._platform.clear()


def test_switches_over_after_checking(stackdir, monkeypatch):
    path, calls = stackdir
    monkeypatch.setattr(setup_app, "check_folder", lambda p, role, kind, other=None: {"status": "ok", "messages": ["900 GB free"]})
    agent.run_folders(None, "/volume1/Collection")
    assert agent.JOB["ok"] is True and agent.mounts(path.read_text())["completed"] == "/volume1/Collection"
    assert calls and calls[0][0] == "up" and "scanarr" in calls[0] and "jellyfin" in calls[0]
    assert (path.parent / "compose.yml.before-folders").exists()


def test_bad_folder_changes_nothing(stackdir, monkeypatch):
    path, calls = stackdir
    before = path.read_text()
    monkeypatch.setattr(setup_app, "check_folder", lambda *a, **k: {"status": "error", "messages": ["That location doesn't exist"]})
    agent.run_folders("/volume3/typo", None)
    assert agent.JOB["ok"] is False and path.read_text() == before and calls == []
    assert any("doesn't exist" in s["detail"] for s in agent.JOB["steps"])


def test_rolls_back_when_scanarr_does_not_come_up(stackdir, monkeypatch):
    path, calls = stackdir
    before = path.read_text()
    monkeypatch.setattr(setup_app, "check_folder", lambda *a, **k: {"status": "ok", "messages": []})
    ups = iter([False, True])
    monkeypatch.setattr(agent, "healthy", lambda *a, **k: next(ups))
    agent.run_folders(None, "/volume1/Collection")
    assert agent.JOB["ok"] is False and path.read_text() == before and len(calls) == 2
    assert agent.JOB["steps"][-1]["name"] == "Roll back" and agent.JOB["steps"][-1]["status"] == "ok"


def test_same_folders_is_a_no_op(stackdir, monkeypatch):
    path, calls = stackdir
    monkeypatch.setattr(setup_app, "check_folder", lambda *a, **k: {"status": "ok", "messages": []})
    agent.run_folders("/volume2/scanarr/temp", None)
    assert agent.JOB["ok"] is True and calls == []


def test_agent_endpoints_need_the_token(stackdir, monkeypatch):
    monkeypatch.setattr(agent, "TOKEN", "t0k")
    c = TestClient(agent.app)
    assert c.get("/folders").status_code == 401
    r = c.get("/folders", headers={"X-Token": "t0k"})
    assert r.status_code == 200 and r.json()["completed"] == "/volume1/media"
    assert c.post("/folders", json={}, headers={"X-Token": "t0k"}).status_code == 400
    agent.JOB["running"] = True
    assert c.post("/folders", json={"temp": "/x/y"}, headers={"X-Token": "t0k"}).status_code == 409   # one job at a time
    agent.JOB["running"] = False


# --- Scanarr side
class FakeQB:
    prefs = {}

    def __init__(self, torrents):
        self.torrents = torrents

    def list(self):
        return self.torrents

    def set_preferences(self, p):
        FakeQB.prefs = p

    def close(self):
        pass


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app import activity, main
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1
    cfg = config.load()
    cfg["stack"] = {"managed": True}
    config.save(cfg)
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    yield c, main
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1


def test_temp_change_waits_for_running_downloads(client, monkeypatch):
    c, main = client
    from app import updates
    started = []
    monkeypatch.setattr(updates, "folders_change", lambda t, d: started.append((t, d)) or {"ok": True})
    monkeypatch.setattr(main, "_qb", lambda: FakeQB([{"name": "Dune", "progress": 0.4, "tags": ""}]))
    r = c.post("/api/stack/folders", json={"temp": "/volume2/new-temp"})
    assert r.status_code == 409 and "still in Temp" in r.json()["detail"] and started == []
    assert c.post("/api/stack/folders", json={"temp": "/volume2/new-temp", "force": True}).status_code == 200
    assert c.post("/api/stack/folders", json={"completed": "/volume1/Collection"}).status_code == 200   # Collection: no wait
    assert started == [("/volume2/new-temp", None), (None, "/volume1/Collection")]


def test_qbittorrent_pointed_back_at_the_stack_folders(client, monkeypatch):
    c, main = client
    monkeypatch.setattr(main, "_qb", lambda: FakeQB([]))
    assert c.post("/api/qbit/paths").status_code == 200
    assert FakeQB.prefs == {"save_path": "/data/completed", "temp_path": "/data/temp", "temp_path_enabled": True}


def test_new_installs_say_collection(monkeypatch):
    for k in ("TEMP", "COMPLETED", "CONFIG"):
        monkeypatch.delenv(f"SCANARR_{k}", raising=False)
    assert setup_app.suggestions("windows", probe=False)["completed"] == "C:\\Scanarr\\collection"
    assert setup_app.suggestions("mac", probe=False)["completed"].endswith("/Scanarr/collection")
    assert setup_app.suggestions("linux", probe=False)["completed"] == "/srv/scanarr/collection"
