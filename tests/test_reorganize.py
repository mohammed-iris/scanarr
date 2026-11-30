"""Re-organize library: preview touches nothing, apply renames (with subtitles) and can be undone."""
import os

import pytest

from app import activity, processor, reorganize
from tests.test_flow import FakeQB, NoTMDb, TMDbWithTitles, cfg_for, mk, MB, env  # noqa: F401 (env = autouse fixture)


class _Subs:
    enabled = False
    def close(self): pass


def _use(monkeypatch, tmdb):
    monkeypatch.setattr(processor, "make_clients", lambda cfg: (_Subs(), tmdb))


@pytest.fixture
def lib(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    return tmp_path / "completed", cfg


def run(phase, cfg):
    (reorganize.preview if phase == "preview" else reorganize.apply)(cfg)
    return reorganize.status()


def test_preview_then_apply_adds_episode_title_and_moves_subs(lib, monkeypatch):
    c, cfg = lib
    _use(monkeypatch, TMDbWithTitles())
    v = c / "TV/The Bear/Season 02/The Bear S02E03.mkv"
    mk(v, 80 * MB)
    (c / "TV/The Bear/Season 02/The Bear S02E03.en.srt").write_text("1")
    reorganize._reset("preview")
    j = run("preview", cfg)
    assert [x["to"].replace("\\", "/") for x in j["changes"]] == ["TV/The Bear/Season 02/The Bear S02E03 - Sundae.mkv"]
    assert v.exists()                                     # preview touched nothing
    reorganize._reset("apply")
    j = run("apply", cfg)
    assert j["applied"] == 1 and not j["failed"]
    new = c / "TV/The Bear/Season 02/The Bear S02E03 - Sundae.mkv"
    assert new.exists() and not v.exists()
    assert (c / "TV/The Bear/Season 02/The Bear S02E03 - Sundae.en.srt").exists()
    rid = activity.renames()[0]["id"]
    processor.undo(rid)                                   # undo puts both back
    assert v.exists() and (c / "TV/The Bear/Season 02/The Bear S02E03.en.srt").exists()


def test_clean_names_unchanged_and_unsure_left_alone(lib, monkeypatch):
    c, cfg = lib
    _use(monkeypatch, NoTMDb())
    mk(c / "Movies/Inception (2010)/Inception (2010).mkv", 80 * MB)
    odd = c / "Movies/home video.mkv"
    mk(odd, 80 * MB)
    reorganize._reset("preview")
    j = run("preview", cfg)
    assert j["unchanged"] == 1 and not j["changes"]
    assert len(j["skipped"]) == 1 and "home video" in j["skipped"][0]["path"]
    assert odd.exists()


def test_bare_episode_name_uses_show_folder_and_cleans_old_folder(lib, monkeypatch):
    c, cfg = lib
    _use(monkeypatch, NoTMDb())
    mk(c / "TV/Fool Night/S1/Fool.Night.S01E02.1080p.WEB.mkv", 80 * MB)
    reorganize._reset("preview")
    j = run("preview", cfg)
    assert [x["to"].replace("\\", "/") for x in j["changes"]] == ["TV/Fool Night/Season 01/Fool Night S01E02.mkv"]
    reorganize._reset("apply")
    run("apply", cfg)
    assert (c / "TV/Fool Night/Season 01/Fool Night S01E02.mkv").exists()
    assert not (c / "TV/Fool Night/S1").exists()           # emptied folder removed
    assert (c / "TV/Fool Night").exists()                  # category/show folders kept


def test_two_files_same_target_second_is_skipped(lib, monkeypatch):
    c, cfg = lib
    _use(monkeypatch, NoTMDb())
    mk(c / "TV/Show/a/Show.S01E01.720p.mkv", 80 * MB)
    mk(c / "TV/Show/b/Show.S01E01.1080p.mkv", 80 * MB)
    reorganize._reset("preview")
    j = run("preview", cfg)
    assert len(j["changes"]) == 1 and len(j["skipped"]) == 1


def test_apply_needs_preview_and_never_overwrites(lib, monkeypatch):
    c, cfg = lib
    reorganize.JOB["changes"] = []
    with pytest.raises(ValueError):
        reorganize.start("apply", cfg)
    src, dst = c / "TV/X/x.mkv", c / "TV/X/Season 01/X S01E01.mkv"
    mk(src, 80 * MB)
    mk(dst, 80 * MB)
    with pytest.raises(ValueError):
        reorganize.move_one(str(src), str(dst), cfg)
    assert src.exists()
