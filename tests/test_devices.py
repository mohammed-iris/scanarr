"""Setup wizard device choice: Windows / Mac / NAS-Linux detection and Mac paths."""
import json

import pytest

from app import setup_app


def fake_docker(osname, kernel, c_drive=None, volume1=False, users="iris\nShared\n"):
    """A stand-in for the docker CLI. c_drive: which Docker Desktop prefix shows a C: drive (None = a Mac)."""
    def run(*args, input=None, timeout=120):
        if args[0] == "info":
            return 0, json.dumps({"OperatingSystem": osname, "KernelVersion": kernel, "OSType": "linux",
                                  "Architecture": "aarch64", "Name": "docker-desktop"}), ""
        mount = next((a for a in args if str(a).startswith("type=bind")), "")
        if "source=/run/desktop/mnt/host/c," in mount or "source=/host_mnt/c," in mount:
            return (0, "Windows", "") if c_drive and f"source={c_drive}/c," in mount else (1, "", "does not exist")
        if "source=/volume1," in mount:
            return (0, "", "") if volume1 else (1, "", "does not exist")
        if "source=/volume2," in mount:
            return 1, "", "does not exist"
        if "source=/Users," in mount:
            return 0, users, ""
        return 0, "", ""
    return run


@pytest.fixture(autouse=True)
def fresh_platform(monkeypatch):
    setup_app._platform.clear()
    monkeypatch.setattr(setup_app, "self_image", lambda: "scanarr:test")
    for k in ("TEMP", "COMPLETED", "CONFIG"):
        monkeypatch.delenv(f"SCANARR_{k}", raising=False)
    yield
    setup_app._platform.clear()


@pytest.mark.parametrize("osname,kernel,c_drive,volume1,expected", [
    ("Docker Desktop", "6.10.14-linuxkit", None, False, "mac"),                         # Docker Desktop on a Mac
    ("OrbStack", "6.11.0-orbstack", None, False, "mac"),
    ("Docker Desktop", "5.15.167.4-microsoft-standard-WSL2", "/run/desktop/mnt/host", False, "windows"),
    ("Docker Desktop", "6.10.14-linuxkit", "/host_mnt", False, "windows"),               # Hyper-V backend
    ("UGOS Pro", "6.1.0", None, True, "nas"),
    ("Ubuntu 24.04 LTS", "6.8.0", None, False, "linux"),
])
def test_device_detected(monkeypatch, osname, kernel, c_drive, volume1, expected):
    monkeypatch.setattr(setup_app, "docker", fake_docker(osname, kernel, c_drive, volume1))
    p = setup_app.platform()
    assert p["kind"] == expected
    assert bool(p["desktop_prefix"]) == (expected == "windows")


def test_mac_suggestions_use_the_mac_account(monkeypatch):
    monkeypatch.setattr(setup_app, "docker", fake_docker("Docker Desktop", "linuxkit"))
    s = setup_app.suggestions("mac")
    assert s["temp"] == "/Users/iris/Scanarr/temp"
    assert all(setup_app.path_format_problem(v, "mac") is None for v in s.values())
    # several accounts: no guessing
    monkeypatch.setattr(setup_app, "docker", fake_docker("Docker Desktop", "linuxkit", users="iris\nafifa\n"))
    assert setup_app.suggestions("mac")["temp"] == "/Users/you/Scanarr/temp"


def test_all_suggestions_only_probe_this_device(monkeypatch):
    calls = []
    monkeypatch.setattr(setup_app, "docker", lambda *a, **k: calls.append(a) or (1, "", ""))
    s = setup_app.all_suggestions("windows")
    assert set(s) == {"windows", "mac", "nas", "linux"}
    assert s["mac"]["temp"].startswith("/Users/") and s["nas"]["completed"] == "/volume1/media"
    assert calls == []                                   # nothing to probe for Windows' static defaults


def test_windows_script_folders_dont_leak_into_mac(monkeypatch):
    monkeypatch.setenv("SCANARR_TEMP", r"C:\T")
    monkeypatch.setenv("SCANARR_COMPLETED", r"C:\C")
    monkeypatch.setenv("SCANARR_CONFIG", r"C:\G")
    assert setup_app.suggestions("windows")["temp"] == r"C:\T"
    assert setup_app.suggestions("mac", probe=False)["temp"] == "/Users/you/Scanarr/temp"


@pytest.mark.parametrize("path,ok", [
    ("/Users/iris/Scanarr/temp", True),
    ("/Volumes/Media/Completed", True),
    (r"C:\Scanarr\temp", False),
    ("Users/iris/temp", False),
    ("/Users", False), ("/Users/iris", False), ("/Volumes/Media", False),
    ("/System/Library/x", False), ("/Library/Scanarr", False), ("/Applications/x", False),
])
def test_mac_path_rules(path, ok):
    assert (setup_app.path_format_problem(path, "mac") is None) == ok


def test_windows_still_needs_windows_paths():
    assert setup_app.path_format_problem("/Users/iris/temp", "windows")
    assert setup_app.path_format_problem(r"C:\Scanarr\temp", "windows") is None


def test_mac_paths_go_to_docker_unchanged(monkeypatch):
    a = {"temp": "/Users/iris/Scanarr/temp", "completed": "/Volumes/Media/Completed", "config": "/Users/iris/Scanarr/config"}
    b = setup_app._engine_answers(dict(a), "mac")
    assert {k: b[k] for k in a} == a


def test_repair_shows_mac_paths_as_mac_paths():
    assert setup_app._display_path("/host_mnt/Users/iris/Scanarr/temp") == "/Users/iris/Scanarr/temp"
    assert setup_app._display_path("/run/desktop/mnt/host/c/Scanarr/temp") == "C:\\Scanarr\\temp"


def test_mac_never_creates_a_missing_drive(monkeypatch):
    """A mistyped /Volumes/<drive> must not be created on the Mac's own disk."""
    monkeypatch.setattr(setup_app, "has_docker", lambda: True)
    setup_app._platform.update(kind="mac", desktop_prefix="")
    runs = []

    def run(*args, input=None, timeout=120):
        runs.append(args)
        return 1, "", "bind source path does not exist"
    monkeypatch.setattr(setup_app, "docker", run)
    r = setup_app.check_folder("/Volumes/Typo/Completed", "completed", "mac")
    assert r["status"] == "error" and "doesn't exist" in r["messages"][0]
    mounts = [a for args in runs for a in args if str(a).startswith("type=bind")]
    assert all("source=/Volumes," not in m for m in mounts)   # never walked up to /Volumes itself


def test_mac_folder_not_shared_with_docker(monkeypatch):
    monkeypatch.setattr(setup_app, "has_docker", lambda: True)
    setup_app._platform.update(kind="mac", desktop_prefix="")
    monkeypatch.setattr(setup_app, "docker", lambda *a, **k: (125, "", "Error: mounts denied: The path /Users/iris/x is not shared from the host"))
    r = setup_app.check_folder("/Users/iris/x/temp", "temp", "mac")
    assert r["status"] == "error" and "File sharing" in r["messages"][0]


def test_mac_and_linux_scripts_fill_in_the_folders(monkeypatch):
    for k, v in (("TEMP", "/Users/iris/Scanarr/Temp"), ("COMPLETED", "/Users/iris/Scanarr/Completed"), ("CONFIG", "/Users/iris/Scanarr/Config")):
        monkeypatch.setenv(f"SCANARR_{k}", v)
    assert setup_app.suggestions("mac", probe=False)["completed"] == "/Users/iris/Scanarr/Completed"
    assert setup_app.suggestions("linux", probe=False)["temp"] == "/Users/iris/Scanarr/Temp"
    assert setup_app.suggestions("windows", probe=False)["temp"] == "C:\\Scanarr\\temp"   # wrong kind of path: ignored
