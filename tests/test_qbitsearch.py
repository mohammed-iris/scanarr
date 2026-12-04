"""qBittorrent search plugins: results like Prowlarr's, the QBit tab, the fallback when Prowlarr is down."""
import asyncio

import pytest
from fastapi import HTTPException

from app import addtorrent, config, indexers, main, qbitsearch
from test_flow import env  # noqa: F401

MAG = "magnet:?xt=urn:btih:" + "a" * 40


class FakeSearchQB:
    def __init__(self, plugins=({"name": "piratebay", "enabled": True},), results=(), stop_after=1):
        self.plugins, self.results, self.stop_after = list(plugins), list(results), stop_after
        self.polls, self.deleted, self.started = 0, [], []

    def search_plugins(self):
        return self.plugins

    def search_start(self, q, cat):
        self.started.append((q, cat))
        return 7

    def search_status(self, sid):
        self.polls += 1
        return {"id": sid, "status": "Stopped" if self.polls >= self.stop_after else "Running"}

    def search_results(self, sid):
        return {"results": self.results}

    def search_delete(self, sid):
        self.deleted.append(sid)

    def close(self):
        pass


R = [{"fileName": "Night.of.the.Living.Dead.1968.1080p.BluRay", "fileUrl": MAG, "fileSize": 7 * 2 ** 30, "nbSeeders": 90,
      "nbLeechers": 3, "engineName": "thepiratebay", "descrLink": "https://tpb/1", "pubDate": 1700000000},
     {"fileName": "Night.of.the.Living.Dead.1968.1080p.BluRay", "fileUrl": MAG, "fileSize": 7 * 2 ** 30, "nbSeeders": 40,
      "nbLeechers": 1, "engineName": "knaben"},
     {"fileName": "Show.S01E02.720p", "fileUrl": "https://site/x.torrent", "fileSize": 1, "nbSeeders": 1, "nbLeechers": 0, "siteUrl": "https://www.site.org"},
     {"fileName": "", "fileUrl": MAG}]


def test_normalize_like_prowlarr():
    a = qbitsearch.normalize(R[0])
    assert (a["kind"], a["category"], a["indexer"], a["source"], a["infohash"]) == ("movies", "Movies", "thepiratebay", "qbit", "a" * 40)
    assert a["comments"] == "https://tpb/1" and a["published"].startswith("2023-11-14")
    b = qbitsearch.normalize(R[2])
    assert b["kind"] == "tv" and b["indexer"] == "site.org" and b["torrent_url"] == "https://site/x.torrent"
    assert qbitsearch.normalize(R[3]) is None
    assert qbitsearch.normalize(R[0], "audio")["category"] == "Audio"


def test_search_waits_merges_and_cleans_up(monkeypatch):
    monkeypatch.setattr(qbitsearch.time, "sleep", lambda s: None)
    qb = FakeSearchQB(results=R, stop_after=3)
    out = qbitsearch.search(config.load(), "night of the living dead", "movies", qb=qb)
    assert qb.started == [("night of the living dead", "movies")] and qb.deleted == [7] and qb.polls == 3
    titles = [r["title"] for r in out["results"]]
    assert titles.count("Night.of.the.Living.Dead.1968.1080p.BluRay") == 1         # duplicate shown once
    merged = out["results"][0]
    assert merged["seeders"] == 90 and set(merged["sources"]) == {"thepiratebay", "knaben"}
    assert out["errors"] == []


def test_search_with_no_plugins_says_so():
    out = qbitsearch.search(config.load(), "x", qb=FakeSearchQB(plugins=[{"name": "p", "enabled": False}]))
    assert out["results"] == [] and "no search plugins" in out["errors"][0]["error"]


def test_prowlarr_down():
    idx = [{"name": "A"}, {"name": "B"}]
    assert qbitsearch.prowlarr_down([], {}, [])
    assert qbitsearch.prowlarr_down(idx, {"results": [], "errors": [{"indexer": "A"}, {"indexer": "B"}]}, [])
    assert not qbitsearch.prowlarr_down(idx, {"results": [], "errors": [{"indexer": "A"}]}, [])    # B answered: nothing matched
    assert not qbitsearch.prowlarr_down(idx, {"results": [{"title": "x"}], "errors": []}, [])


def _fake_search(results):
    def f(cfg, q, cat, timeout):
        return {"results": [qbitsearch.normalize(r) for r in results if qbitsearch.normalize(r)], "errors": [], "plugins": ["p"]}
    return f


def test_api_falls_back_when_prowlarr_unreachable(monkeypatch):
    async def none(cfg):
        return [], [{"indexer": "Prowlarr", "error": "can't reach Prowlarr"}]
    monkeypatch.setattr(indexers, "all_indexers", none)
    monkeypatch.setattr(qbitsearch, "search", _fake_search(R))
    monkeypatch.setattr(main, "_mark_library", lambda results, cfg: None)
    out = asyncio.run(main.search("night", "all"))
    assert out["fallback"] == "qbit" and out["results"] and all(r["source"] == "qbit" for r in out["results"])
    cfg = config.load()
    cfg["qbit_search"] = "off"
    config.save(cfg)
    with pytest.raises(HTTPException):
        asyncio.run(main.search("night", "all"))


def test_api_always_merges_and_qbit_tab(monkeypatch):
    async def idx(cfg):
        return [{"name": "YTS", "url": "x"}], []

    async def prowl(i, q, cat, timeout=40):
        return {"results": [{"title": "Night.of.the.Living.Dead.1968.1080p.BluRay", "indexer": "YTS", "size": 7 * 2 ** 30,
                             "seeders": 200, "leechers": 0, "download": MAG, "infohash": "a" * 40, "category": "Movies",
                             "kind": "movies"}], "errors": [], "slow": []}
    monkeypatch.setattr(indexers, "all_indexers", idx)
    monkeypatch.setattr(indexers, "search_all", prowl)
    monkeypatch.setattr(qbitsearch, "search", _fake_search(R))
    monkeypatch.setattr(main, "_mark_library", lambda results, cfg: None)
    out = asyncio.run(main.search("night", "all"))
    assert "fallback" not in out and len(out["results"]) == 1                     # fallback mode: Prowlarr answered
    cfg = config.load()
    cfg["qbit_search"] = "always"
    config.save(cfg)
    out = asyncio.run(main.search("night", "all"))
    night = [r for r in out["results"] if r["title"].startswith("Night")]
    assert len(night) == 1 and "YTS" in night[0]["sources"] and len(out["results"]) == 2
    out = asyncio.run(main.search("night", "all", src="qbit"))
    assert out["source"] == "qbit" and all(r["source"] == "qbit" for r in out["results"])


def test_plugin_install_needs_a_py_link():
    with pytest.raises(HTTPException) as e:
        main.qbit_plugin_action("install", {"url": "https://example.com/notaplugin"})
    assert e.value.status_code == 400


def test_shared_video_link_reaches_the_add_box():
    assert addtorrent.find_link("Watch this", "https://youtu.be/dhIHm7EvOZ4", "") == "https://youtu.be/dhIHm7EvOZ4"
    assert addtorrent.find_link("x " + MAG, "https://youtu.be/dhIHm7EvOZ4") == MAG
