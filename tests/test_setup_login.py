"""Setup wizard: secret link (or your own login) required for everything except /api/ping; removes itself after a good install."""
import base64

from fastapi.testclient import TestClient

from app import setup_app


def _auth(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def test_link_key_is_random_and_required():
    k = setup_app.KEY
    assert len(k) >= 20
    c = TestClient(setup_app.app)
    assert c.get("/api/ping").status_code == 200                    # open: only says it's up
    r = c.get("/")
    assert r.status_code == 401 and "SETUP KEY" in r.text and "www-authenticate" not in r.headers   # page, no popup
    for path in ("/api/env", "/api/job"):
        assert c.get(path).status_code == 401
    assert c.get("/?key=wrong").status_code == 401 and "not right" in c.get("/?key=wrong").text
    assert c.get("/api/job", headers=_auth(setup_app.LOGIN["user"], setup_app.LOGIN["password"])).status_code == 401  # no hidden login
    assert c.post("/api/uninstall", json={"confirm": "UNINSTALL"}).status_code == 401


def test_link_signs_in_and_hides_the_key():
    c = TestClient(setup_app.app)
    r = c.get(f"/?key={setup_app.KEY}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"                   # key leaves the address bar
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "samesite=strict" in ck
    assert c.get("/api/job").status_code == 200                                    # cookie from now on
    assert c.get("/").status_code == 200
    c2 = TestClient(setup_app.app)
    c2.cookies.set(setup_app.COOKIE, "guess")
    assert c2.get("/api/job").status_code == 401
    assert c2.get(f"/api/job?key={setup_app.KEY}").status_code == 401              # the key in a URL only works on pages


def test_link_printed_in_log(capsys):
    setup_app.show_login()
    out = capsys.readouterr().out
    assert f"http://<this-machine>:9700/?key={setup_app.KEY}" in out and f"SETUP KEY: {setup_app.KEY}" in out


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
    c.get(f"/?key={setup_app.KEY}")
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
        c = TestClient(m.app)
        assert c.get("/api/job", headers=_auth("iris", "Pw7x")).status_code == 200
        assert "Basic" in c.get("/?basic=1").headers["www-authenticate"]
    finally:
        monkeypatch.delenv("SETUP_USERNAME")
        monkeypatch.delenv("SETUP_PASSWORD")
        importlib.reload(setup_app)


def test_auto_stop_default_is_two_minutes(monkeypatch):
    monkeypatch.delenv("SETUP_AUTO_STOP_MINUTES", raising=False)
    assert setup_app._minutes("SETUP_AUTO_STOP_MINUTES", "2") == 2
    monkeypatch.setenv("SETUP_AUTO_STOP_MINUTES", "nonsense")
    assert setup_app._minutes("SETUP_AUTO_STOP_MINUTES", "2") == 2
