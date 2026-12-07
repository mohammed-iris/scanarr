"""qBittorrent search plugins: the Torrent tab, plugin install/update, results in Scanarr's shape."""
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

    def search_start(self, q, cat, plugins="enabled"):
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


def test_normalize():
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


def _fake_search(results):
    def f(cfg, q, cat, timeout):
        return {"results": [qbitsearch.normalize(r) for r in results if qbitsearch.normalize(r)], "errors": [], "plugins": ["p"]}
    return f


def test_the_plugins_are_the_torrent_tab(monkeypatch):
    """The plugins answer, plus any Torznab feeds you added (merged)."""
    feeds = []

    async def idx(cfg):
        return [{"name": "Knaben", "plugin": "knaben", "source": "qbit", "url": "qbit:knaben"}] + feeds, []

    async def torznab(i, q, cat, timeout=40):
        assert [x["name"] for x in i] == ["Feed"]          # plugins are never sent to the Torznab search
        return {"results": [{"title": "Other.Release.2020", "indexer": "Feed", "size": 5, "seeders": 3, "download": "x",
                             "infohash": "b" * 40, "category": "Other", "kind": "other"}], "errors": [], "slow": []}
    monkeypatch.setattr(indexers, "all_indexers", idx)
    monkeypatch.setattr(indexers, "search_all", torznab)
    monkeypatch.setattr(qbitsearch, "search", _fake_search(R))
    monkeypatch.setattr(main, "_mark_library", lambda results, cfg: None)
    out = asyncio.run(main.search("night", "all"))
    assert out["source"] == "qbit" and len(out["results"]) == 2 and "fallback" not in out
    feeds.append({"name": "Feed", "url": "http://feed/api", "source": "manual"})
    out = asyncio.run(main.search("night", "all", src="prowlarr"))       # 1.8 apps still send src=prowlarr
    assert {r["title"] for r in out["results"]} == {"Night.of.the.Living.Dead.1968.1080p.BluRay", "Show.S01E02.720p", "Other.Release.2020"}
    out = asyncio.run(main.search("night", "all", src="qbit"))            # only the plugins
    assert out["source"] == "qbit" and all(r["source"] == "qbit" for r in out["results"])


def test_a_qbit_error_is_a_502(monkeypatch):
    async def idx(cfg):
        return [], []

    def broken(cfg, q, cat, timeout):
        raise RuntimeError("qBittorrent's search isn't available: 409")
    monkeypatch.setattr(indexers, "all_indexers", idx)
    monkeypatch.setattr(qbitsearch, "search", broken)
    with pytest.raises(HTTPException) as e:
        asyncio.run(main.search("night", "all"))
    assert e.value.status_code == 502


def test_merging_twice_keeps_every_site():
    a = {"title": "X.2010.1080p", "indexer": "YTS", "seeders": 5, "size": 1, "infohash": "c" * 40}
    b = dict(a, indexer="The Pirate Bay", seeders=9)
    once = indexers.merge_duplicates([a, b])
    assert once[0]["sources"] == ["The Pirate Bay", "YTS"]
    twice = indexers.merge_duplicates(once + [dict(a, indexer="Knaben", seeders=1)])
    assert twice[0]["sources"] == ["The Pirate Bay", "YTS", "Knaben"]


def test_result_names_use_the_site_name():
    names = {"thepiratebay": "The Pirate Bay", "piratebay": "Old TPB"}
    assert qbitsearch.normalize(R[0], names=names)["indexer"] == "The Pirate Bay"     # exact match, not "piratebay"
    assert qbitsearch.normalize(R[1], names=names)["indexer"] == "knaben"              # unknown: as qBittorrent says


def test_wanted_plugins_follow_the_wizard():
    assert qbitsearch.wanted_plugins({"stack": {"indexers": ["yts", "Knaben", "1337x"]}}) == ["yts", "knaben"]
    assert qbitsearch.wanted_plugins({"stack": {"indexers": ["1337x"]}}) == list(qbitsearch.CATALOGUE)   # none has a plugin: all
    assert qbitsearch.plugin_url("yts", {}).endswith("/plugins/yts.py")
    assert qbitsearch.plugin_url("yts", {"plugin_base": "http://x/p/"}) == "http://x/p/yts.py"


class FakePluginQB:
    def __init__(self):
        self.installed, self.enabled = {"knaben": {"name": "knaben", "version": "1.00", "enabled": False}}, []

    def plugin_install(self, url):
        name = url.rsplit("/", 1)[1][:-3]
        self.installed[name] = {"name": name, "version": "2.00", "enabled": True}

    def search_plugins(self):
        return list(self.installed.values())

    def plugin_enable(self, name, on):
        self.enabled.append(name)
        self.installed[name]["enabled"] = on

    def plugins_update(self):
        pass


def test_install_plugins_waits_and_enables(monkeypatch):
    monkeypatch.setattr(qbitsearch.time, "sleep", lambda s: None)
    qb = FakePluginQB()
    got = qbitsearch.install_plugins({}, qb, ["knaben", "yts"])
    assert got == {"knaben": "2.00", "yts": "2.00"}


def test_daily_update_never_re_adds_a_removed_plugin(monkeypatch):
    monkeypatch.setattr(qbitsearch.time, "sleep", lambda s: None)
    qb = FakePluginQB()
    changed = qbitsearch.update_plugins({}, qb)
    assert changed == {"knaben": "2.00"} and set(qb.installed) == {"knaben"}


def test_plugin_install_needs_a_py_link():
    with pytest.raises(HTTPException) as e:
        main.qbit_plugin_action("install", {"url": "https://example.com/notaplugin"})
    assert e.value.status_code == 400


def test_shared_video_link_reaches_the_add_box():
    assert addtorrent.find_link("Watch this", "https://youtu.be/dhIHm7EvOZ4", "") == "https://youtu.be/dhIHm7EvOZ4"
    assert addtorrent.find_link("x " + MAG, "https://youtu.be/dhIHm7EvOZ4") == MAG
