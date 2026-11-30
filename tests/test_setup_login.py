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
