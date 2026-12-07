"""Name lookup: candidate titles, scoring, sources, hash identification, remembered corrections."""
from app import matcher, memory, naming, reorganize
from app.subtitles import OpenSubtitles
from tests.test_flow import FakeQB, MB, NoTMDb, cfg_for, env, mk  # noqa: F401


class Fake:
    """A source that answers from a fixed list: every film whose title shares a word with the query."""
    name, rank = "fake", 0

    def __init__(self, films, kind="movie"):
        self.films, self.kind = films, kind

    def handles(self, kind):
        return kind == self.kind

    def search(self, kind, q, year=None):
        qw = set(matcher.toks(q))
        return [f for f in self.films if qw & set(matcher.toks(f["title"]))]


GODFATHERS = [{"title": "The Godfather", "year": 1972, "language": "English", "popularity": 90, "id": 238},
              {"title": "Godfather", "year": 1991, "language": "Malayalam", "popularity": 4, "id": 107000}]


def test_language_and_title_pick_the_regional_film_and_correct_the_year():
    name = "Untitled List Godfather Malayalam Full Movie ｜ Mukesh ｜ Kanaka ｜ Siddique Lal (2000)"
    m = matcher.identify("movie", name, [Fake(GODFATHERS)], title="Godfather", year=2000, lang="Malayalam")
    assert (m["title"], m["year"], m["id"]) == ("Godfather", 1991, 107000)


def test_queries_split_segments_and_drop_cast_and_junk():
    qs = matcher.queries("Untitled List കിലുക്കം | Kilukkam | Mohanlal, Jagathi & Revathi | Full Movie.mp4")
    assert qs[0] == "Kilukkam" and not any("Full" in q or "Untitled" in q for q in qs)


def test_junk_words_never_count_as_title_words():
    films = [{"title": "Sandesham", "year": 1991, "language": "Malayalam", "id": 1},
             {"title": "The List", "year": 2020, "language": "English", "popularity": 50, "id": 2},
             {"title": "Full Movie", "year": 2012, "language": "English", "id": 3}]
    m = matcher.identify("movie", "Untitled List Sandesham Full Movie", [Fake(films)])
    assert m["title"] == "Sandesham"


def test_longer_title_beats_a_word_inside_it():
    films = [{"title": "Speaking", "year": 2015, "id": 1, "popularity": 30},
             {"title": "Ramji Rao Speaking", "year": 1989, "language": "Malayalam", "id": 2}]
    m = matcher.identify("movie", "Untitled List Ramji Rao Speaking | Full Movie", [Fake(films)])
    assert m["title"] == "Ramji Rao Speaking"


def test_two_equally_good_films_means_not_sure():
    films = [{"title": "Drishyam", "year": 2013, "language": "Malayalam", "id": 1},
             {"title": "Drishyam", "year": 2015, "language": "Hindi", "id": 2}]
    assert matcher.identify("movie", "Drishyam.1080p.mkv", [Fake(films)]) is None
    assert matcher.identify("movie", "Drishyam.2013.1080p.mkv", [Fake(films)])["id"] == 1


def test_nothing_close_enough_is_none():
    films = [{"title": "Inception", "year": 2010, "id": 1}]
    assert matcher.identify("movie", "home video final v2.mp4", [Fake(films)]) is None


def test_second_source_fills_tmdb_id_and_poster():
    a = Fake([{"title": "Kilukkam", "year": 1991, "language": "Malayalam", "tmdb_id": 5555, "id": None}])
    a.name, a.rank = "wikidata", 1
    m = matcher.identify("movie", "Kilukkam (1991).mkv", [a])
    assert m["id"] == 5555 and m["source"] == "wikidata"


def test_wikidata_parse():
    ents = {"Q1": {"labels": {"en": {"value": "Kilukkam"}}, "claims": {
        "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q11424"}}}}],
        "P577": [{"mainsnak": {"datavalue": {"value": {"time": "+1991-08-15T00:00:00Z"}}}}],
        "P364": [{"mainsnak": {"datavalue": {"value": {"id": "Q36236"}}}}],
        "P1476": [{"mainsnak": {"datavalue": {"value": {"text": "കിലുക്കം", "language": "ml"}}}}],
        "P4947": [{"mainsnak": {"datavalue": {"value": "29456"}}}]}},
        "Q2": {"labels": {"en": {"value": "Kilukkam (song)"}}, "claims": {
            "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q7366"}}}}]}}}
    out = matcher.WikidataSource.parse("movie", ["Q1", "Q2"], ents)
    assert out == [{"title": "Kilukkam", "original_title": "കിലുക്കം", "year": 1991, "language": "Malayalam",
                    "tmdb_id": 29456, "id": None, "wikidata": "Q1"}]


def test_native_script_name_matches_original_title():
    films = [{"title": "Kilukkam", "original_title": "കിലുക്കം", "year": 1991, "language": "Malayalam", "id": 1}]
    m = matcher.identify("movie", "കിലുക്കം (1991).mp4", [Fake(films)], title="Kilukkam")
    assert m and m["id"] == 1


def test_opensubtitles_identify_needs_a_confirmed_hash():
    class R:
        def __init__(self, d): self.d = d
        def raise_for_status(self): pass
        def json(self): return self.d

    class C:
        def __init__(self, d): self.d = d
        def get(self, url, params=None): return R(self.d)

    o = OpenSubtitles("k")
    o.c = C({"data": [{"attributes": {"moviehash_match": False, "feature_details": {"title": "Wrong", "year": 1}}},
                      {"attributes": {"moviehash_match": True, "feature_details": {
                          "title": "Kilukkam", "year": 1991, "tmdb_id": 29456, "imdb_id": 101, "feature_type": "Movie"}}}]})
    assert o.identify("abc") == {"title": "Kilukkam", "year": 1991, "tmdb_id": 29456, "imdb": 101, "kind": "movie",
                                 "season": None, "episode": None}
    o.c = C({"data": [{"attributes": {"moviehash_match": False, "feature_details": {"title": "Wrong"}}}]})
    assert o.identify("abc") is None


def test_remembered_correction_matches_a_similar_name():
    memory.learn("title:ramji rao speaking", kind="movies", title="Ramji Rao Speaking", year=1989)
    assert memory.similar(naming.title_key("Ramji Rao Speaking 1989 Malayalam Full Movie HD"))["year"] == 1989
    assert memory.similar("title:ramji") is None              # too different
    assert memory.similar("title:rao speaking") is None       # first word differs


def test_check_collection_corrects_a_wrong_year(tmp_path, monkeypatch):
    films = [{"title": "Kilukkam", "year": 1991, "language": "Malayalam", "id": 29456}]
    monkeypatch.setattr(matcher, "sources", lambda cfg, tmdb: [Fake(films)])
    cfg = cfg_for(FakeQB(tmp_path))
    old = tmp_path / "completed/Movies/Malayalam/Kilukkam (2000)/Kilukkam (2000).webm"
    mk(old, 300 * MB)
    what, dst = reorganize.plan_one(str(old), 300 * MB, str(tmp_path / "completed/Movies"), "movies", cfg, NoTMDb(), {})
    assert what == "move" and dst.endswith("Movies/Malayalam/Kilukkam (1991)/Kilukkam (1991).webm"), dst


# ---- movie or show? ----------------------------------------------------------------------------------
class Both:
    """Films and shows from fixed lists; a source that answers both kinds."""
    name, rank = "fake", 0

    def __init__(self, films=(), shows=()):
        self.by = {"movie": list(films), "tv": list(shows)}

    def handles(self, kind):
        return True

    def search(self, kind, q, year=None):
        qw = set(matcher.toks(q))
        return [f for f in self.by[kind] if qw & set(matcher.toks(f["title"]))]


def _plan(label, files, films=(), shows=()):
    from app import processor
    src = Both(films, shows)
    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(matcher, "sources", lambda cfg, tmdb: [src])
    try:
        from app import config
        return processor.movie_or_show(label, files, config.load(), NoTMDb())
    finally:
        mp.undo()


V = [{"name": "x.mkv", "size": 900 * MB}]
PE2 = {"title": "Planet Earth II", "year": 2016, "id": 1, "popularity": 50}


def test_a_docuseries_typed_movie_is_a_show_when_only_a_show_matches():
    assert _plan("Planet.Earth.II.2016.2160p.UHD.BluRay", V, shows=[PE2]) == "tv"


def test_miniseries_part_in_the_name_asks_for_a_show():
    cosmos_show = {"title": "Cosmos A Spacetime Odyssey", "year": 2014, "id": 2}
    assert _plan("Cosmos.A.Spacetime.Odyssey.Part.1.720p", V, shows=[cosmos_show]) == "tv"


def test_a_real_film_stays_a_film_even_with_a_same_named_show():
    film = {"title": "Dune", "year": 2021, "id": 3, "popularity": 90}
    show = {"title": "Dune", "year": 2000, "id": 4, "popularity": 5}
    assert _plan("Dune.2021.1080p.WEB-DL", V, films=[film], shows=[show]) == "movies"


def test_part_two_film_with_a_better_film_match_stays_a_film():
    film = {"title": "Dune Part Two", "year": 2024, "id": 5, "popularity": 90}
    show = {"title": "Dune", "year": 2000, "id": 6}
    assert _plan("Dune.Part.Two.2024.2160p.WEB-DL", V, films=[film], shows=[show]) == "movies"


def test_episode_numbers_in_files_are_a_show_without_asking():
    files = [{"name": "Show.S01E01.mkv", "size": 900 * MB}, {"name": "Show.S01E02.mkv", "size": 900 * MB}]
    assert _plan("Some Show Pack", files) == "tv"


def test_nothing_matches_means_a_film_as_before():
    assert _plan("Obscure.Thing.2019.1080p", V) == "movies"


def test_plan_any_files_the_docuseries_as_tv(tmp_path, monkeypatch):
    from app import config, processor
    src = Both(shows=[{"title": "Planet Earth II", "year": 2016, "id": 1, "popularity": 50}])
    monkeypatch.setattr(matcher, "sources", lambda cfg, tmdb: [src])
    cfg = cfg_for(FakeQB(tmp_path))
    files = [{"name": "Planet.Earth.II.2016.Part.1.mkv", "size": 900 * MB}]
    items, kind = processor.plan_any("Planet.Earth.II.2016.Part.1", files, "movies", cfg, NoTMDb())
    assert kind == "tv" and "Planet Earth II" in items[0]["dst"] and "S01E01" in items[0]["dst"]
