"""Setup wizard: random login required for everything except /api/ping; removes itself after a good install."""
import base64

from fastapi.testclient import TestClient

from app import setup_app


def _auth(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def test_login_is_random_and_required():
    u, p = setup_app.LOGIN["user"], setup_app.LOGIN["password"]
    assert u.startswith("setup-") and len(p) >= 16
    c = TestClient(setup_app.app)
    assert c.get("/api/ping").status_code == 200                    # open: only says it's up
    for path in ("/", "/api/env", "/api/job"):
        r = c.get(path)
        assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    assert c.get("/api/job", headers=_auth(u, "wrong")).status_code == 401
    assert c.get("/api/job", headers=_auth("setup-xxxx", p)).status_code == 401
    assert c.get("/api/job", headers={"Authorization": "Basic !!!"}).status_code == 401
    assert c.get("/api/job", headers=_auth(u, p)).status_code == 200
    assert c.post("/api/uninstall", json={"confirm": "UNINSTALL"}).status_code == 401


def test_login_printed_in_log(capsys):
    setup_app.show_login()
    out = capsys.readouterr().out
    assert f"SETUP LOGIN  user: {setup_app.LOGIN['user']}  password: {setup_app.LOGIN['password']}" in out


def test_auto_stop_only_after_success(monkeypatch):
    calls = []
    monkeypatch.setattr(setup_app, "_remove_self", lambda delay=2: calls.append(delay))
    monkeypatch.setattr(setup_app, "AUTO_STOP_MINUTES", 10)
    setup_app.JOB.update(ok=False, auto_stop_at=None)
    setup_app._auto_stop()
    assert calls == [] and setup_app.JOB["auto_stop_at"] is None
    setup_app.JOB.update(ok=True)
    setup_app._auto_stop()
    assert calls == [600] and setup_app.JOB["auto_stop_at"]
    monkeypatch.setattr(setup_app, "AUTO_STOP_MINUTES", 0)
    calls.clear()
    setup_app._auto_stop()
    assert calls == []
    setup_app.JOB.update(ok=None, auto_stop_at=None)


def test_idle_wizard_removes_itself(monkeypatch):
    monkeypatch.setattr(setup_app, "IDLE_MINUTES", 60)
    setup_app.JOB.update(running=False, auto_stop_at=None)
    setup_app.LAST_USE["ts"] = 1000.0
    assert not setup_app.idle_due(now=1000.0 + 59 * 60)
    assert setup_app.idle_due(now=1000.0 + 60 * 60)
    setup_app.JOB.update(running=True)                       # never in the middle of an install
    assert not setup_app.idle_due(now=1000.0 + 600 * 60)
    setup_app.JOB.update(running=False, auto_stop_at=5.0)    # success: the 2-minute removal takes over
    assert not setup_app.idle_due(now=1000.0 + 600 * 60)
    monkeypatch.setattr(setup_app, "IDLE_MINUTES", 0)        # SETUP_IDLE_MINUTES=0 turns it off
    setup_app.JOB.update(auto_stop_at=None)
    assert not setup_app.idle_due(now=1000.0 + 600 * 60)


def test_using_the_wizard_resets_the_idle_clock():
    from fastapi.testclient import TestClient
    setup_app.LAST_USE["ts"] = 0.0
    c = TestClient(setup_app.app)
    assert c.get("/api/ping").status_code == 200 and setup_app.LAST_USE["ts"] == 0.0       # open path: not "use"
    assert c.get("/api/ping2", auth=("x", "y")).status_code == 401 and setup_app.LAST_USE["ts"] == 0.0
    c.get("/", auth=(setup_app.LOGIN["user"], setup_app.LOGIN["password"]))
    assert setup_app.LAST_USE["ts"] > 0


def test_own_login_from_environment(monkeypatch, capsys):
    import importlib
    monkeypatch.setenv("SETUP_USERNAME", "iris")
    monkeypatch.setenv("SETUP_PASSWORD", "Pw7x")
    m = importlib.reload(setup_app)
    try:
        assert m.LOGIN == {"user": "iris", "password": "Pw7x"} and m.CUSTOM_LOGIN
        m.show_login()
        out = capsys.readouterr().out
        assert "Pw7x" not in out and "your login" in out and "WARNING" in out      # never printed, weak warned
    finally:
        monkeypatch.delenv("SETUP_USERNAME")
        monkeypatch.delenv("SETUP_PASSWORD")
        importlib.reload(setup_app)


def test_auto_stop_default_is_two_minutes(monkeypatch):
    monkeypatch.delenv("SETUP_AUTO_STOP_MINUTES", raising=False)
    assert setup_app._minutes("SETUP_AUTO_STOP_MINUTES", "2") == 2
    monkeypatch.setenv("SETUP_AUTO_STOP_MINUTES", "nonsense")
    assert setup_app._minutes("SETUP_AUTO_STOP_MINUTES", "2") == 2
