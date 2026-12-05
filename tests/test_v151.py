"""1.5.1: Re-organize applies only the changes you ticked."""
import time

import pytest

from app import reorganize


def _wait():
    for _ in range(100):
        if reorganize.JOB["state"] != "running":
            return
        time.sleep(0.02)


def test_apply_only_ticked(monkeypatch):
    moved = []
    monkeypatch.setattr(reorganize, "move_one", lambda src, dst, cfg, change=None: moved.append(src))
    monkeypatch.setattr(reorganize.processor, "refresh_index", lambda cfg=None: None)
    reorganize.JOB.update(state="done", changes=[{"src": f"/a/{i}.mkv", "dst": f"/b/{i}.mkv", "from": f"{i}.mkv"} for i in range(4)])
    assert reorganize.start("apply", {"folders": {"completed": "/", "temp": "/t"}}, selected=[0, 2])
    _wait()
    assert moved == ["/a/0.mkv", "/a/2.mkv"] and reorganize.JOB["applied"] == 2


def test_apply_nothing_ticked_is_refused(monkeypatch):
    reorganize.JOB.update(state="done", changes=[{"src": "/a/x.mkv", "dst": "/b/x.mkv", "from": "x.mkv"}])
    with pytest.raises(ValueError):
        reorganize.start("apply", {"folders": {"completed": "/", "temp": "/t"}}, selected=[])
    assert reorganize.JOB["changes"] == []
    reorganize.JOB.update(state="idle", changes=[])
