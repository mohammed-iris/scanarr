"""1.5 pipeline: Temp/<source> -> Unsorted -> Movies|TV/<Language>/..., Scanarr's .nfo, notes, Incoming retired."""
import json
import os


from app import activity, naming, processor, reorganize
from test_flow import MB, FakeQB, NoSubs, cfg_for, env, mk   # noqa: F401  (env: the shared autouse fixture)


class TMDbLang:
    key = "x"

    def __init__(self, lang="ml", title="Kumbalangi Nights", year=2019, show_lang="ko"):
        self.lang, self.title, self.year, self.show_lang = lang, title, year, show_lang

    def movie(self, t, y):
        return {"title": self.title, "year": self.year, "id": 555, "language": self.lang,
                "original_title": "കുമ്പളങ്ങി നൈറ്റ്സ്", "plot": "Four brothers & a house."}

    def show(self, t, y):
        return {"title": t.title() if t else t, "id": 77, "language": self.show_lang, "year": 2020, "plot": ""}

    def episode_titles(self, show_id, season):
        return {}


class TMDbNone:
    key = "x"

    def movie(self, t, y):
        return None

    def show(self, t, y):
        return None


def drop(tmp_path, rel, size=300 * MB):
    p = tmp_path / "completed/Unsorted" / rel
    mk(p, size)
    os.utime(p, (1, 1))                       # older than the "still being copied" wait
    return p


def test_movie_lands_in_language_folder_with_nfo(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    drop(tmp_path, "Kumbalangi.Nights.2019.1080p.WEB-DL.mkv")
    assert processor.unsorted_pass(NoSubs(), TMDbLang(), cfg) == 1
    d = tmp_path / "completed/Movies/Malayalam/Kumbalangi Nights (2019)"
    assert (d / "Kumbalangi Nights (2019).mkv").exists()
    nfo = (d / "Kumbalangi Nights (2019).nfo").read_text(encoding="utf-8")
    assert naming.NFO_MARK in nfo and "<tmdbid>555</tmdbid>" in nfo and "<tag>Malayalam</tag>" in nfo
    assert "&amp;" in nfo and "<originaltitle>" in nfo


def test_language_folders_off_and_nfo_off(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    cfg.update(language_folders=False, write_nfo=False)
    drop(tmp_path, "Kumbalangi.Nights.2019.1080p.mkv")
    processor.unsorted_pass(NoSubs(), TMDbLang(), cfg)
    assert os.listdir(tmp_path / "completed/Movies/Kumbalangi Nights (2019)") == ["Kumbalangi Nights (2019).mkv"]


def test_language_from_release_name_without_tmdb(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    from test_flow import NoTMDb
    drop(tmp_path, "Some.Film.2020.Tamil.1080p.mkv")
    processor.unsorted_pass(NoSubs(), NoTMDb(), cfg)
    assert (tmp_path / "completed/Movies/Tamil/Some Film (2020)/Some Film (2020).mkv").exists()


def test_tv_new_show_gets_language_folder_existing_show_stays(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    old = tmp_path / "completed/TV/Old Show/Season 01/Old Show S01E01.mkv"
    mk(old, 300 * MB)
    activity.library_add(str(old))
    drop(tmp_path, "Old.Show.S01E02.1080p.mkv")
    drop(tmp_path, "New.Show.S01E01.1080p.mkv")
    assert processor.unsorted_pass(NoSubs(), TMDbLang(), cfg) == 2
    assert (tmp_path / "completed/TV/Old Show/Season 01/Old Show S01E02.mkv").exists()      # not split
    assert (tmp_path / "completed/TV/Korean/New Show/Season 01/New Show S01E01.mkv").exists()
    tv = (tmp_path / "completed/TV/Korean/New Show/tvshow.nfo").read_text(encoding="utf-8")
    assert "<uniqueid type=\"tmdb\" default=\"true\">77</uniqueid>" in tv


def test_note_from_a_source_wins_and_is_cleared(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    v = drop(tmp_path, "Yavanika Malayalam Full Movie HD Mammootty.mp4")
    with open(str(v) + processor.NOTE_SUFFIX, "w") as f:
        json.dump({"kind": "movies", "title": "Yavanika", "year": 1982, "language": "Malayalam",
                   "source": "https://www.youtube.com/watch?v=dhIHm7EvOZ4"}, f)
    assert processor.unsorted_pass(NoSubs(), TMDbNone(), cfg) == 1     # no TMDb match needed with a title + year
    d = tmp_path / "completed/Movies/Malayalam/Yavanika (1982)"
    assert (d / "Yavanika (1982).mp4").exists()
    assert "youtube.com" in (d / "Yavanika (1982).nfo").read_text(encoding="utf-8")
    assert os.listdir(tmp_path / "completed/Unsorted") == []


def test_note_title_beats_a_different_tmdb_film(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    v = drop(tmp_path, "x.mp4")
    with open(str(v) + processor.NOTE_SUFFIX, "w") as f:
        json.dump({"kind": "movies", "title": "Yavanika", "year": 1982, "language": "ml"}, f)
    processor.unsorted_pass(NoSubs(), TMDbLang(title="Yavanika", year=2010), cfg)
    assert (tmp_path / "completed/Movies/Malayalam/Yavanika (1982)/Yavanika (1982).mp4").exists()


def test_unsorted_leaves_torrent_files_alone(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    p = drop(tmp_path, "Film.2021.1080p/Film.2021.1080p.mkv")
    processor.note_torrents(cfg, [{"content_path": str(p.parent)}])
    assert processor.unsorted_pass(NoSubs(), TMDbLang(), cfg) == 0 and p.exists()
    processor._active["ok"] = False                     # cycle hasn't read qBittorrent yet: wait
    processor._active["paths"] = []
    assert processor.unsorted_pass(NoSubs(), TMDbLang(), cfg) == 0 and p.exists()


def test_release_leftovers_cleared_but_not_other_videos(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    drop(tmp_path, "Film.2021.1080p/Film.2021.1080p.mkv")
    mk(tmp_path / "completed/Unsorted/Film.2021.1080p/Film.2021.nfo", 100)
    mk(tmp_path / "completed/Unsorted/Film.2021.1080p/RARBG.txt", 100)
    processor.unsorted_pass(NoSubs(), TMDbLang(title="Film", year=2021, lang="en"), cfg)
    assert not (tmp_path / "completed/Unsorted/Film.2021.1080p").exists()
    assert (tmp_path / "completed/Movies/English/Film (2021)/Film (2021).mkv").exists()


def test_route_external_torrent_to_temp_qbit_and_unsorted(tmp_path):
    calls = []

    class Q(FakeQB):
        def set_paths(self, h, save=None, download=None):
            calls.append((h, save, download))
    t = {"hash": "e1", "name": "Film.2021.1080p", "category": "", "tags": "", "progress": 0.2, "state": "downloading"}
    qb = Q(tmp_path, [t], {"e1": [{"name": "Film.2021.1080p.mkv", "size": 900 * MB}]})
    cfg = cfg_for(qb)
    assert processor.route_pass(qb, cfg, {"movies": "movies"}, qb.list()) == 1
    assert calls == [("e1", str(tmp_path / "completed/Unsorted"), str(tmp_path / "temp/QBit"))]
    assert processor.route_pass(qb, cfg, {"movies": "movies"}, qb.list()) == 0      # tagged: once


def test_incoming_leftovers_move_to_unsorted(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    mk(tmp_path / "completed/Incoming/Left.2020.mkv", 300 * MB)
    owned = tmp_path / "completed/Incoming/Busy.2021"
    mk(owned / "Busy.2021.mkv", 300 * MB)
    processor.note_torrents(cfg, [{"content_path": str(owned)}])
    assert processor.migrate_incoming(cfg) == 1
    assert (tmp_path / "completed/Unsorted/Left.2020.mkv").exists() and owned.exists()
    processor.note_torrents(cfg, [])
    processor.migrate_incoming(cfg)
    assert not (tmp_path / "completed/Incoming").exists()


def test_in_library_finds_language_folder_copy(tmp_path):
    root = str(tmp_path / "completed/Movies")
    activity.library_add(os.path.join(root, "Malayalam", "Yavanika (1982)", "Yavanika (1982).mkv"))
    assert activity.library_find(os.path.join(root, "Yavanika (1982)", "Yavanika (1982).mkv"), root=root)
    assert activity.library_find(os.path.join(root, "Yavanika (1982)"), root=root)
    assert not activity.library_find(os.path.join(root, "Yavanika (1982)", "Yavanika (1982).mkv"))
    assert not activity.library_find(os.path.join(root, "Other (1982)", "Other (1982).mkv"), root=root)


def test_undo_takes_scanarr_nfo_and_empty_folders(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    drop(tmp_path, "Kumbalangi.Nights.2019.1080p.mkv")
    processor.unsorted_pass(NoSubs(), TMDbLang(), cfg)
    rid = activity.renames()[0]["id"]
    processor.undo(rid, cfg)
    assert not (tmp_path / "completed/Movies/Malayalam").exists()


def test_reorganize_moves_into_language_folders_and_reads_tv_language_dir(tmp_path):
    cfg = cfg_for(FakeQB(tmp_path))
    old = tmp_path / "completed/Movies/Kumbalangi Nights (2019)/Kumbalangi Nights (2019).mkv"
    mk(old, 300 * MB)
    extra = {}
    what, dst = reorganize.plan_one(str(old), 300 * MB, str(tmp_path / "completed/Movies"), "movies", cfg, TMDbLang(), extra)
    assert what == "move" and "Malayalam" in dst and extra["nfo"]["tmdb_id"] == 555
    reorganize.move_one(str(old), dst, cfg, extra)
    assert os.path.exists(os.path.splitext(dst)[0] + ".nfo")
    assert reorganize._label(str(tmp_path / "completed/TV/Korean/My Show/Season 01/S01E01.mkv"),
                             str(tmp_path / "completed/TV"), "tv") == "My Show S01E01"
