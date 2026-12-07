"""Test all / per-indexer tests: a real search for a qBittorrent plugin, a caps request for a Torznab feed."""
import asyncio
import time

import httpx
import pytest

from app import indexers, qbitsearch


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    indexers.TESTS.clear()
    indexers.reset_health()
    calls = []

    def handler(req):
        calls.append((req.method, str(req.url)))
        if req.url.host == "broken":
            return httpx.Response(200, text='<error code="100" description="Unable to connect to indexer"/>')
        return httpx.Response(200, text="<caps><searching/></caps>")
    real = httpx.AsyncClient
    monkeypatch.setattr(indexers.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))

    def plugin_test(qcfg, name, timeout=45):
        calls.append(("plugin", name))
        return None if name == "yts" else "no results: the site may be down or blocked, or the plugin needs an update"
    monkeypatch.setattr(qbitsearch, "test_plugin", plugin_test)
    yield calls


IDX = [{"name": "YTS", "plugin": "yts", "url": "qbit:yts", "source": "qbit"},
       {"name": "Broken", "url": "http://broken/api", "source": "manual"},
       {"name": "Knaben", "plugin": "knaben", "url": "qbit:knaben", "source": "qbit"},
       {"name": "Feed", "url": "http://feed/api", "source": "manual"}]


def test_results_and_reason():
    out = asyncio.run(indexers.test_many(IDX))
    assert out["YTS"]["ok"] is True and out["YTS"]["error"] is None
    assert out["Feed"]["ok"] is True
    assert out["Broken"]["ok"] is False and out["Broken"]["error"] == "Unable to connect to indexer"
    assert out["Knaben"]["ok"] is False and "no results" in out["Knaben"]["error"]


def test_passing_test_unpauses(clean):
    indexers.HEALTH["YTS"] = {"ok": 0, "fail": 3, "streak": 3, "skip_until": time.time() + 999}
    assert indexers.skipped("YTS")
    asyncio.run(indexers.test_many(IDX[:1]))
    assert not indexers.skipped("YTS")


def test_recent_test_reused_unless_fresh(clean):
    asyncio.run(indexers.test_many(IDX[:1]))
    n = len(clean)
    asyncio.run(indexers.test_many(IDX[:1], fresh=False))
    assert len(clean) == n                       # reused, no new search
    asyncio.run(indexers.test_many(IDX[:1], fresh=True))
    assert len(clean) > n


def test_endpoint_and_health(monkeypatch, tmp_path):
    from app import config, main
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))

    async def fake_all(cfg):
        return IDX, []
    monkeypatch.setattr(indexers, "all_indexers", fake_all)
    r = asyncio.run(main.indexers_test({"names": ["Broken"]}))
    assert list(r["results"]) == ["Broken"] and r["results"]["Broken"]["ok"] is False
    h = asyncio.run(main.indexer_health())
    assert [x["test"]["ok"] if x["test"] else None for x in h["indexers"]] == [None, False, None, None]
