import asyncio

from app import indexers, config

XML = '<rss><channel></channel></rss>'


def _fake(delay, fail=None):
    async def f(client, idx, q, cat):
        await asyncio.sleep(delay)
        if fail:
            raise fail
        return indexers.parse_torznab(XML, idx["name"])
    return f


def setup_function():
    indexers.reset_health()


def test_slow_indexer_is_listed_but_kept(monkeypatch):
    monkeypatch.setattr(indexers, "_search_one", _fake(0.6))
    out = asyncio.run(indexers.search_all([{"name": "TPB", "url": "http://x/api"}], "q", timeout=1))
    assert out["errors"] == []
    assert out["slow"] == [{"indexer": "TPB", "seconds": 1}]


def test_timeout_skips_this_search_only(monkeypatch):
    monkeypatch.setattr(indexers, "_search_one", _fake(5))
    for _ in range(5):
        out = asyncio.run(indexers.search_all([{"name": "TPB", "url": "http://x/api"}], "q", timeout=0.2))
        assert out["errors"][0]["timeout"] is True
        assert "skipped for this search" in out["errors"][0]["error"]
    assert not indexers.skipped("TPB")  # timeouts never trigger the 30-minute block


def test_real_errors_still_block(monkeypatch):
    monkeypatch.setattr(indexers, "_search_one", _fake(0, RuntimeError("403 Forbidden")))
    for _ in range(indexers.FAIL_LIMIT):
        out = asyncio.run(indexers.search_all([{"name": "Bad", "url": "http://x/api"}], "q", timeout=1))
        assert "timeout" not in out["errors"][0]
    assert indexers.skipped("Bad")


def test_old_default_timeout_migrates():
    assert config.DEFAULTS["indexer_timeout"] == 40
    assert config._migrate({"indexer_timeout": 15})["indexer_timeout"] == 40
    assert config._migrate({"indexer_timeout": 25})["indexer_timeout"] == 25
