"""Updater: the only always-on part with Docker access, and it's optional.

- Reachable only inside the stack's private network (no ports published) and only with the token
  the setup wizard generated (Scanarr has the same token).
- Does one thing: move the stack to a newer Scanarr release, using the qBittorrent version that
  release was tested with. Moving to 1.9 or later also takes out Prowlarr, FlareSolverr, Jellyfin and
  Tailscale (stack.RETIRED; their config folders stay on your disk). Saves the old compose file first and rolls back automatically if
  Scanarr doesn't come up healthy.
- Never touches your folders.
"""
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time

import httpx
from fastapi import Body, FastAPI, Header, HTTPException

from . import stack
from .version import __version__

log = logging.getLogger("scanarr.agent")
app = FastAPI(title="Scanarr updater", docs_url=None, redoc_url=None, openapi_url=None)

COMPOSE = os.environ.get("COMPOSE_FILE", "/stack/compose.yml")
PROJECT = "scanarr"
TOKEN = os.environ.get("SCANARR_AGENT_TOKEN", "")
SCANARR_URL = os.environ.get("SCANARR_URL", "http://scanarr:9797")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
JOB = {"running": False, "steps": [], "ok": None, "from": None, "to": None, "ts": None}
_lock = threading.Lock()


def _auth(token):
    if not TOKEN or not token or not hmac.compare_digest(token, TOKEN):
        raise HTTPException(401, "bad token")


def docker(*args, timeout=600):
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def compose(*args, timeout=900):
    return docker("compose", "-p", PROJECT, "-f", COMPOSE, *args, timeout=timeout)


PINNED = ("qbittorrent",)   # moved to the version each release was tested with
# init settings only the retired services used (SCANARR_TS_KEY was a Tailscale login key)
RETIRED_ENV = ("SCANARR_JELLYFIN", "SCANARR_JELLYFIN_PORT", "SCANARR_TAILSCALE", "SCANARR_TS_KEY", "SCANARR_TS_HTTPS",
               "SCANARR_FLARESOLVERR", "SCANARR_PROWLARR", "SCANARR_PROWLARR_KEY")


def services(versions):
    """Services to (re)start: qBittorrent and Scanarr, plus Prowlarr and FlareSolverr when an older stack
    has them (a rollback to a version before 1.9 brings them back)."""
    return ["qbittorrent"] + (["prowlarr"] if versions.get("prowlarr") else []) + ["scanarr"] + \
        (["flaresolverr"] if versions.get("flaresolverr") else [])


def has_service(text, name):
    return re.search(rf"^  {re.escape(name)}:", text, re.M) is not None


def drop_retired(text):
    """Compose text without the services Scanarr no longer runs (stack.RETIRED) and their init settings."""
    out, skip = [], False
    env = re.compile(rf"^\s+({'|'.join(RETIRED_ENV)}):")
    for line in text.split("\n"):
        m = re.match(r"^  ([\w-]+):", line)
        if m or re.match(r"^\S", line):
            skip = bool(m) and m.group(1) in stack.RETIRED
        if skip or env.match(line):
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def current_versions(text=None):
    text = text if text is not None else open(COMPOSE, encoding="utf-8").read()
    imgs = re.findall(r"^\s+image: (\S+)", text, re.M)
    mine = next((i for i in imgs if i.startswith(stack.IMAGE + ":")), "")
    return {"scanarr": mine.rsplit(":", 1)[-1] if mine else None,
            "qbittorrent": next((i for i in imgs if "qbittorrent" in i), None),
            "prowlarr": next((i for i in imgs if "prowlarr" in i), None),
            "flaresolverr": next((i for i in imgs if "flaresolverr" in i), None)}


def rewrite(text, new_tag, pins):
    """New compose text: Scanarr image -> new tag, qBittorrent -> the version that release was tested with.
    From 1.9 on, the retired services are taken out."""
    text = re.sub(rf"(^\s+image: ){re.escape(stack.IMAGE)}:\S+", rf"\g<1>{stack.IMAGE}:{new_tag}", text, flags=re.M)
    for key in PINNED:
        img = pins.get(key)
        if img and re.fullmatch(r"[\w./:-]+", img):
            text = re.sub(rf"(^\s+image: )\S*{key}\S*", rf"\g<1>{img}", text, flags=re.M)
    if tuple(int(x) for x in new_tag.split(".")[:2]) >= (1, 9):
        text = drop_retired(text)
    if "logging:" not in text:          # stacks made before 1.3.2: add the Docker log limit on this update
        text = "\n".join(stack._with_log_limits(text.split("\n")))
    return text


def write_compose(text):
    """Written next to the old file and swapped in, so a power cut never leaves half a compose file."""
    tmp = COMPOSE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, COMPOSE)


def pull(img):
    code, _, err = docker("pull", img)
    if code and docker("image", "inspect", img, timeout=30)[0] != 0:
        raise RuntimeError(f"couldn't download {img}: {err[-200:]}")


def _step(name, status="run", detail=""):
    for s in JOB["steps"]:
        if s["name"] == name:
            s.update(status=status, detail=detail)
            return
    JOB["steps"].append({"name": name, "status": status, "detail": detail})


def healthy(timeout=240):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(f"{SCANARR_URL}/login", timeout=5).status_code == 200:
                code, out, _ = docker("inspect", "scanarr", "--format", "{{.State.Status}}", timeout=20)
                if code == 0 and out == "running":
                    return True
        except httpx.HTTPError:
            pass
        time.sleep(4)
    return False


def run_update(tag):
    old_text = open(COMPOSE, encoding="utf-8").read()
    old = current_versions(old_text)
    JOB.update(running=True, steps=[], ok=None, ts=time.time(), kind="update", **{"from": old["scanarr"], "to": tag})
    backup = f"{COMPOSE}.before-{old['scanarr'] or 'unknown'}"
    try:
        img = f"{stack.IMAGE}:{tag}"
        _step("Download Scanarr " + tag)
        pull(img)
        _step("Download Scanarr " + tag, "ok")

        _step("Check tested versions")
        code, out, err = docker("run", "--rm", "--network", "none", img, "versions", timeout=120)
        try:
            pins = json.loads(out.splitlines()[-1])
        except (ValueError, IndexError):
            raise RuntimeError(f"the new version didn't start ({err[-200:]})") from None
        _step("Check tested versions", "ok", f"qBittorrent {pins.get('qbittorrent')}")

        for key in PINNED:
            if pins.get(key) and old.get(key) and pins[key] != old.get(key):   # only apps this stack has
                _step(f"Download {key}")
                pull(pins[key])
                _step(f"Download {key}", "ok", pins[key])

        _step("Switch over")
        shutil.copy2(COMPOSE, backup)
        new_text = rewrite(old_text, tag, pins)
        write_compose(new_text)
        gone = [s for s in stack.RETIRED if has_service(old_text, s) and not has_service(new_text, s)]
        # the updater itself stays as is; --remove-orphans takes out the containers of services that are gone
        code, out, err = compose("up", "-d", *(["--remove-orphans"] if gone else []), *services(current_versions(new_text)))
        if code or not healthy():
            raise RuntimeError("the new version didn't come up healthy" + (f": {(err or out)[-300:]}" if code else ""))
        _step("Switch over", "ok", f"now on {tag}")
        if gone:
            _step("Remove " + ", ".join(s.capitalize() for s in gone), "ok",
                  "no longer part of Scanarr; their settings folders are still on your disk")
        JOB.update(ok=True)
        # last: the updater itself (after a pause, so Scanarr can still read this result)
        if refresh_self(delay=20):
            _step("Update the updater", "ok", "it restarts itself in a moment")
    except Exception as e:
        for s in JOB["steps"]:
            if s["status"] == "run":
                s.update(status="error", detail=str(e)[:400])
        if os.path.exists(backup) and open(COMPOSE, encoding="utf-8").read() != old_text:
            _step("Roll back", "run", f"returning to {old['scanarr']}")
            shutil.copy2(backup, COMPOSE)
            code, out, err = compose("up", "-d", *services(old))
            _step("Roll back", "ok" if code == 0 and healthy(180) else "error",
                  f"back on {old['scanarr']}" if code == 0 else (err or out)[-300:])
        JOB.update(ok=False)
        log.warning("update to %s failed: %s", tag, e)
    finally:
        JOB.update(running=False)


# ---------------------------------------------------------------- your folders (Temp / Collection)
# Inside the containers the paths never change (/data/temp, /data/completed); only which folder on your
# disk is connected there. So qBittorrent and Scanarr keep working as they are.
MOUNT_TARGETS = {"temp": (":/data/temp",), "completed": (":/data/completed", ":/media:ro"), "config": (":/config-root",)}
_VOL = re.compile(r'^(\s+- )"(.+?)(:/data/temp|:/data/completed|:/media:ro|:/config-root)"\s*$')


def mounts(text):
    """Folders on your disk connected as Temp, Collection and Config, read from the compose file."""
    out = {}
    for line in text.splitlines():
        m = _VOL.match(line)
        if m:
            role = next(r for r, ends in MOUNT_TARGETS.items() if m.group(3) in ends)
            out.setdefault(role, stack.unquote(m.group(2)))
    return out


def set_mounts(text, temp=None, completed=None):
    """Compose text with Temp and/or Collection connected to other folders (every service that has them)."""
    new = {"temp": temp, "completed": completed}

    def fix(line):
        m = _VOL.match(line)
        if not m:
            return line
        role = next(r for r, ends in MOUNT_TARGETS.items() if m.group(3) in ends)
        if not new.get(role):
            return line
        return m.group(1) + stack._q(new[role] + m.group(3))
    return "\n".join(fix(line) for line in text.split("\n"))


def run_folders(temp, completed):
    """Check the new folders, switch the stack over, roll back if Scanarr doesn't come up."""
    from . import setup_app
    old_text = open(COMPOSE, encoding="utf-8").read()
    cur = mounts(old_text)
    JOB.update(running=True, steps=[], ok=None, ts=time.time(), kind="folders", **{"from": None, "to": None})
    backup = f"{COMPOSE}.before-folders"
    try:
        kind = setup_app.platform().get("kind", "linux")
        engine = {}
        for role, path in (("temp", temp), ("completed", completed)):
            if not path:
                continue
            label = "Collection" if role == "completed" else "Temp"
            _step(f"Check {label} folder")
            res = setup_app.check_folder(path, role, kind)
            if res["status"] == "error":
                raise RuntimeError(f"{label}: " + " ".join(res["messages"]))
            engine[role] = setup_app.engine_path(path) if setup_app.is_win(kind) else path.rstrip("/") or "/"
            _step(f"Check {label} folder", "ok", " ".join(res["messages"])[:200])
        if not engine or all(engine.get(r) == cur.get(r) for r in engine):
            _step("Nothing to change", "ok", "those are already your folders")
            JOB.update(ok=True)
            return
        _step("Switch over")
        shutil.copy2(COMPOSE, backup)
        write_compose(set_mounts(old_text, engine.get("temp"), engine.get("completed")))
        svc = services(current_versions(old_text)) + [s for s in ("jellyfin",) if has_service(old_text, s)]
        code, out, err = compose("up", "-d", *svc)
        if code or not healthy():
            raise RuntimeError("Scanarr didn't come up with the new folders" + (f": {(err or out)[-300:]}" if code else ""))
        _step("Switch over", "ok", "connected: " + ", ".join(
            f"{'Collection' if r == 'completed' else 'Temp'} = {setup_app._display_path(p)}" for r, p in engine.items()))
        JOB.update(ok=True)
    except Exception as e:
        for s_ in JOB["steps"]:
            if s_["status"] == "run":
                s_.update(status="error", detail=str(e)[:400])
        if os.path.exists(backup) and open(COMPOSE, encoding="utf-8").read() != old_text:
            _step("Roll back", "run", "returning to your previous folders")
            shutil.copy2(backup, COMPOSE)
            code, out, err = compose("up", "-d", *services(current_versions(old_text)))
            _step("Roll back", "ok" if code == 0 and healthy(180) else "error",
                  "back on your previous folders" if code == 0 else (err or out)[-300:])
        JOB.update(ok=False)
        log.warning("folder change failed: %s", e)
    finally:
        JOB.update(running=False)


def _start(target, *args):
    with _lock:
        if JOB["running"]:
            raise HTTPException(409, "the updater is busy (an update or folder change is running)")
        JOB["running"] = True
    threading.Thread(target=target, args=args, daemon=True).start()
    return {"ok": True}


@app.get("/folders")
def folders_get(x_token: str = Header(None)):
    _auth(x_token)
    from . import setup_app
    try:
        cur = mounts(open(COMPOSE, encoding="utf-8").read())
    except OSError as e:
        raise HTTPException(500, f"compose file not readable: {e}")
    return {"kind": setup_app.platform().get("kind"),
            **{r: setup_app._display_path(p) for r, p in cur.items()}}


@app.post("/folders/check")
def folders_check(body: dict = Body(...), x_token: str = Header(None)):
    _auth(x_token)
    from . import setup_app
    role = body.get("role") if body.get("role") in ("temp", "completed") else "completed"
    return setup_app.check_folder(str(body.get("path") or ""), role, setup_app.platform().get("kind", "linux"))


@app.post("/folders")
def folders_set(body: dict = Body(...), x_token: str = Header(None)):
    _auth(x_token)
    temp, completed = (str(body.get(k) or "").strip() or None for k in ("temp", "completed"))
    if not (temp or completed):
        raise HTTPException(400, "choose a new Temp or Collection folder")
    return _start(run_folders, temp, completed)


@app.get("/ping")
def ping():
    return {"ok": True, "version": __version__}


# ---------------------------------------------------------------- the updater updates itself
def refresh_self(delay=3):
    """Recreate the updater with the image in the compose file. A process can't replace its own container,
    so a short-lived helper container does it a few seconds later. Returns True when the helper started."""
    cid = os.environ.get("HOSTNAME", "")
    code, out, _ = docker("inspect", cid, "--format", '{{range .Mounts}}{{if eq .Destination "/stack"}}{{.Source}}{{end}}{{end}}', timeout=20)
    src = out.strip()
    try:
        text = open(COMPOSE, encoding="utf-8").read()
    except OSError:
        return False
    tag = current_versions(text).get("scanarr")
    if code or not src or not tag:
        log.warning("updater self-refresh skipped (stack folder %r, version %r)", src, tag)
        return False
    if tag == __version__:
        return False                     # already the version the compose file asks for
    docker("rm", "-f", "scanarr-updater-refresh", timeout=30)
    # --user 0:0: the image runs as 1000 by default, which can't use the Docker socket. Without it the
    # helper failed silently (and --rm removed its log), so the updater never moved off its old version.
    code, out, err = docker("run", "-d", "--rm", "--user", "0:0", "--name", "scanarr-updater-refresh",
                            "-v", "/var/run/docker.sock:/var/run/docker.sock", "-v", f"{src}:/stack",
                            "--entrypoint", "sh", f"{stack.IMAGE}:{tag}", "-c",
                            f"sleep {int(delay)}; docker compose -p {PROJECT} -f /stack/compose.yml up -d --no-deps updater",
                            timeout=120)
    if code:
        log.warning("updater self-refresh failed: %s", (err or out)[-300:])
    return code == 0


@app.post("/refresh")
def refresh(x_token: str = Header(None)):
    _auth(x_token)
    if JOB["running"]:
        raise HTTPException(409, "the updater is busy")
    return {"ok": True, "started": refresh_self()}


@app.get("/status")
def status(x_token: str = Header(None)):
    _auth(x_token)
    try:
        cur = current_versions()
    except OSError as e:
        raise HTTPException(500, f"compose file not readable: {e}")
    return {"agent": __version__, "current": cur, "job": JOB}


@app.post("/update")
def update(body: dict = Body(...), x_token: str = Header(None)):
    _auth(x_token)
    tag = str(body.get("version") or "").lstrip("v")
    if not VERSION_RE.match(tag):
        raise HTTPException(400, "version must look like 1.2.3")
    return _start(run_update, tag)
