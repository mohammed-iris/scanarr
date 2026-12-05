"""The updater keeps itself up to date; Files -> Refresh."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app import agent, auth, config, stack, updates
from app.version import __version__
from tests.test_stack import answers


@pytest.fixture()
def stackfile(tmp_path, monkeypatch):
    p = tmp_path / "compose.yml"
    p.write_text(stack.compose(answers(updater=True)).replace(f"{stack.IMAGE}:{__version__}", f"{stack.IMAGE}:9.9.9"))
    monkeypatch.setattr(agent, "COMPOSE", str(p))
    monkeypatch.setenv("HOSTNAME", "abc123")
    agent.JOB.update(running=False, steps=[], ok=None)
    return p


def test_ping_tells_the_version():
    assert TestClient(agent.app).get("/ping").json() == {"ok": True, "version": __version__}


def test_refresh_starts_a_helper_with_the_new_image(stackfile, monkeypatch):
    calls = []

    def docker(*a, **k):
        calls.append(a)
        if a[0] == "inspect":
            return 0, "/volume2/docker/scanarr/stack\n", ""
        return 0, "", ""
    monkeypatch.setattr(agent, "docker", docker)
    assert agent.refresh_self(delay=20) is True
    run = next(c for c in calls if c[0] == "run")
    assert "/volume2/docker/scanarr/stack:/stack" in run and f"{stack.IMAGE}:9.9.9" in run
    assert run[run.index("--user") + 1] == "0:0"          # the image's default user can't use the Docker socket
    assert run[-1].startswith("sleep 20;") and "up -d --no-deps updater" in run[-1]


def test_no_refresh_when_already_on_that_version(stackfile, monkeypatch):
    stackfile.write_text(stack.compose(answers(updater=True)))        # compose asks for this version
    calls = []
    monkeypatch.setattr(agent, "docker", lambda *a, **k: calls.append(a) or (0, "/s", ""))
    assert agent.refresh_self() is False and not any(c[0] == "run" for c in calls)


def test_no_refresh_without_the_stack_folder(stackfile, monkeypatch):
    monkeypatch.setattr(agent, "docker", lambda *a, **k: (0, "", ""))      # e.g. not started by the wizard
    assert agent.refresh_self() is False


def test_refresh_endpoint_needs_the_token_and_waits_for_jobs(stackfile, monkeypatch):
    monkeypatch.setattr(agent, "TOKEN", "t")
    monkeypatch.setattr(agent, "refresh_self", lambda delay=3: True)
    c = TestClient(agent.app)
    assert c.post("/refresh").status_code == 401
    assert c.post("/refresh", headers={"X-Token": "t"}).json() == {"ok": True, "started": True}
    agent.JOB["running"] = True
    assert c.post("/refresh", headers={"X-Token": "t"}).status_code == 409
    agent.JOB["running"] = False


# --- Scanarr side
class Resp:
    def __init__(self, code, data=None):
        self.status_code, self._data, self.text = code, data or {}, ""

    def json(self):
        return self._data


@pytest.fixture()
def agent_on(monkeypatch):
    monkeypatch.setattr(updates, "AGENT_URL", "http://updater:9701")
    monkeypatch.setattr(updates, "AGENT_TOKEN", "t")


def test_old_updater_gets_a_clear_message(agent_on, monkeypatch):
    monkeypatch.setattr(httpx, "request", lambda *a, **k: Resp(404, {"detail": "Not Found"}))
    with pytest.raises(RuntimeError) as e:
        updates.folders()
    assert "older Scanarr" in str(e.value) and "up -d updater" in str(e.value)


@pytest.mark.parametrize("ping,refresh,expected", [
    ({"ok": True, "version": __version__}, None, "same"),
    ({"ok": True}, Resp(404), "old"),                                   # a 1.3 / 1.4.0 updater
    ({"ok": True, "version": "1.4.0"}, Resp(200, {"ok": True, "started": True}), "refreshing"),
    ({"ok": True, "version": "1.4.0"}, Resp(200, {"ok": True, "started": False}), "skipped"),
])
def test_sync_updater(agent_on, monkeypatch, ping, refresh, expected):
    posts = []
    monkeypatch.setattr(httpx, "get", lambda *a, **k: Resp(200, ping))
    monkeypatch.setattr(httpx, "post", lambda *a, **k: posts.append(a) or refresh)
    assert updates.sync_updater() == expected
    assert bool(posts) == (refresh is not None)


def test_sync_updater_off_and_unreachable(monkeypatch):
    monkeypatch.setattr(updates, "AGENT_URL", "")
    assert updates.sync_updater() == "off"
    monkeypatch.setattr(updates, "AGENT_URL", "http://updater:9701")
    monkeypatch.setattr(updates, "AGENT_TOKEN", "t")

    def boom(*a, **k):
        raise httpx.ConnectError("no route")
    monkeypatch.setattr(httpx, "get", boom)
    assert updates.sync_updater() == "unreachable"


def test_files_refresh_recounts_the_folders(tmp_path, monkeypatch):
    from app import activity, folders, main, processor
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1
    done = tmp_path / "Collection"
    (done / "Movies" / "Dune Part Two (2024)").mkdir(parents=True)
    (done / "TV" / "Silo").mkdir(parents=True)
    monkeypatch.setattr(folders, "attach", lambda cfg, qb=None: cfg.update(folders={"completed": str(done), "temp": str(tmp_path / "t")}) or cfg)
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    r = c.post("/api/folders/refresh")
    assert r.status_code == 200
    counts = {f["kind"]: f["count"] for f in r.json()["folders"]}
    assert counts.get("movies") == 1 and counts.get("tv") == 1
    assert processor is not None
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1


# --- Files overview updates after renames (no periodic re-reads)
def test_refresh_index_never_raises(monkeypatch):
    from app import folders, processor
    monkeypatch.setattr(folders, "attach", lambda cfg, qb=None: (_ for _ in ()).throw(folders.FoldersUnavailable("no qBittorrent")))
    assert processor.refresh_index({}) is False


def test_undo_and_approve_update_the_files_overview(tmp_path, monkeypatch):
    import threading
    from app import activity, main, processor
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1
    done = threading.Event()
    monkeypatch.setattr(processor, "refresh_index", lambda cfg=None: done.set())
    monkeypatch.setattr(processor, "undo", lambda rid: True)
    monkeypatch.setattr(processor, "approve_review", lambda rid, targets, cfg: None)
    a = auth.ensure(announce=False)
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE, auth.make_token(a))
    for url, body in (("/api/renames/1/undo", None), ("/api/reviews/1/approve", {"targets": []})):
        done.clear()
        assert c.post(url, json=body).status_code == 200
        assert done.wait(2), url
    config._cache.update(mtime=None, data=None)
    activity._gen[0] += 1


def test_reorganize_apply_updates_the_overview(monkeypatch):
    from app import processor, reorganize
    called = []
    monkeypatch.setattr(processor, "refresh_index", lambda cfg=None: called.append(1))
    monkeypatch.setattr(reorganize, "move_one", lambda src, dst, cfg, change=None: None)
    reorganize.JOB.update(changes=[{"src": "/a/x.mkv", "dst": "/a/y.mkv", "from": "x.mkv"}], applied=0, failed=[])
    reorganize.apply({})
    assert called == [1]
    reorganize.JOB.update(changes=[], applied=0, failed=[])
    reorganize.apply({})
    assert called == [1]                     # nothing renamed: no disk read
