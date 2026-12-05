"""Missing-disk guard, automatic backups, damaged settings/database recovery."""
import json
import os
import sqlite3
import zipfile

import pytest

from app import activity, backups, config, folderguard, processor


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "config" / "settings.json"))
    activity.reset_connections()
    folderguard._status["lost"] = []
    processor._fg["lost"] = []
    yield
    activity.reset_connections()


def cfg_for(tmp_path):
    for d in ("completed", "temp"):
        (tmp_path / d).mkdir(exist_ok=True)
    return {"folders": {"completed": str(tmp_path / "completed"), "temp": str(tmp_path / "temp")}}


# ---------------- missing disk
def test_adopt_then_detect_missing_disk(tmp_path, monkeypatch):
    cfg = cfg_for(tmp_path)
    assert folderguard.check(cfg) == []                       # cheap check never adopts (disk may be asleep)
    assert not (tmp_path / "completed" / folderguard.MARKER).exists()
    assert folderguard.check(cfg, deep=True) == []            # housekeeping: markers written
    assert (tmp_path / "completed" / folderguard.MARKER).exists()
    # the container started without the disk: an empty stand-in folder, on another mount
    os.remove(tmp_path / "completed" / folderguard.MARKER)
    monkeypatch.setattr(folderguard, "_mount_sig", lambda p: ["9:9", "/", "/x", "ext4", "/dev/root"] if "completed" in p else None)
    assert folderguard.check(cfg) == ["completed"]
    assert "Collection" in folderguard.message()
    with pytest.raises(ValueError):
        folderguard.guard()


def test_same_mount_means_no_disk_access(tmp_path, monkeypatch):
    cfg = cfg_for(tmp_path)
    folderguard.check(cfg, deep=True)
    monkeypatch.setattr(folderguard, "_read_marker", lambda p: pytest.fail("read the disk"))
    assert folderguard.check(cfg) == []


def test_comes_back_and_confirm(tmp_path, monkeypatch):
    cfg = cfg_for(tmp_path)
    folderguard.check(cfg, deep=True)
    marker = (tmp_path / "completed" / folderguard.MARKER).read_text()
    os.remove(tmp_path / "completed" / folderguard.MARKER)
    assert folderguard.check(cfg, deep=True) == ["completed"]
    (tmp_path / "completed" / folderguard.MARKER).write_text(marker)   # disk mounted again
    assert folderguard.check(cfg) == []
    os.remove(tmp_path / "completed" / folderguard.MARKER)            # replaced disk: you confirm it
    assert folderguard.check(cfg, deep=True) == ["completed"]
    folderguard.confirm(cfg)
    assert folderguard.check(cfg, deep=True) == []


def test_pause_and_resume_downloads():
    class Q:
        def __init__(s):
            s.calls = []

        def control(s, a, hs):
            s.calls.append((a, tuple(hs)))

        def add_tag(s, h, t):
            s.calls.append(("tag", h))

        def remove_tag(s, h, t):
            s.calls.append(("untag", h))
    q = Q()
    assert folderguard.pause_pass(q, [{"hash": "a", "state": "downloading", "tags": ""},
                                      {"hash": "b", "state": "stoppedDL", "tags": ""}], ["completed"]) == ["a"]
    folderguard.pause_pass(q, [{"hash": "a", "state": "stoppedDL", "tags": folderguard.TAG}], [])
    assert ("stop", ("a",)) in q.calls and ("start", ("a",)) in q.calls and ("untag", "a") in q.calls


def test_mount_sig_picks_longest_mount(tmp_path):
    mi = tmp_path / "mountinfo"
    mi.write_text("1 0 8:1 / / rw - ext4 /dev/sda1 rw\n"
                  "2 1 9:0 /volume1/media /data/completed rw - btrfs /dev/md0 rw\n")
    assert folderguard._mount_sig("/data/completed/Movies", str(mi))[:3] == ["9:0", "/volume1/media", "/data/completed"]
    assert folderguard._mount_sig("/data/temp", str(mi))[0] == "8:1"


# ---------------- backups
def test_daily_backup_keeps_last_n():
    config.save({"backup_keep": 3})
    activity.log("x", "ok")
    for d in ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]:
        assert backups.daily(config.load(), today=d)
    assert backups.daily(config.load(), today="2026-12-04") is None       # once a day
    names = [b["name"] for b in backups.listing()]
    assert len(names) == 3 and names[0].endswith("2026-12-04.zip") and not any("12-01" in n for n in names)
    with zipfile.ZipFile(os.path.join(backups.folder(), names[0])) as z:
        assert {"settings.json", "scanarr.db"} <= set(z.namelist())
    with pytest.raises(FileNotFoundError):
        backups.read("../settings.json")


def test_backup_off():
    config.save({"backup_keep": 0})
    assert backups.daily(config.load()) is None and backups.listing() == []


def test_damaged_settings_and_db_restored_from_backup():
    config.save({"backup_keep": 7, "indexer_timeout": 33})
    activity.log("Keep me", "ok")
    backups.daily(config.load(), today="2026-12-01")
    activity.reset_connections()
    with open(config.SETTINGS_FILE, "w") as f:
        f.write('{"broken": ')
    for x in ("-wal", "-shm"):
        if os.path.exists(backups.db_path() + x):
            os.remove(backups.db_path() + x)
    with open(backups.db_path(), "wb") as f:
        f.write(b"SQLite format 3\x00" + b"\xff" * 5000)
    msgs = backups.startup_check()
    assert len(msgs) == 2 and all("restored from the backup of 01 Dec 2026" in m for m in msgs)
    assert config.load()["indexer_timeout"] == 33
    assert [r["torrent"] for r in activity.recent()] == ["Keep me"]
    assert any(".damaged-" in n for n in os.listdir(config.CONFIG_DIR))


def test_damaged_settings_without_backup_start_fresh():
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    with open(config.SETTINGS_FILE, "w") as f:
        f.write("not json")
    msgs = backups.startup_check()
    assert "default settings" in msgs[0]
    assert not os.path.exists(config.SETTINGS_FILE)
    assert config.load()["backup_keep"] == 7


def test_healthy_files_untouched():
    config.save({})
    activity.log("x", "ok")
    assert backups.startup_check() == []
    sqlite3.connect(backups.db_path()).close()
    assert json.load(open(config.SETTINGS_FILE))


def test_stale_shm_is_cleared_at_start(tmp_path, monkeypatch):
    """A damaged scanarr.db-shm crashes SQLite with a bus error (exit 135); it's removed before the first open."""
    from app import backups, config
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    import sqlite3
    c = sqlite3.connect(tmp_path / "scanarr.db")
    c.execute("PRAGMA journal_mode=WAL"); c.execute("CREATE TABLE t(x)"); c.execute("INSERT INTO t VALUES(1)"); c.commit(); c.close()
    (tmp_path / "scanarr.db-shm").write_bytes(b"\x00" * 7)      # truncated / garbage
    backups.startup_check()
    assert not (tmp_path / "scanarr.db-shm").exists()
    assert sqlite3.connect(tmp_path / "scanarr.db").execute("SELECT x FROM t").fetchone()[0] == 1
