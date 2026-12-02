"""Test all / per-indexer tests through Prowlarr's own test endpoint."""
import asyncio
import json
import time

import httpx
import pytest

from app import indexers

P = {"url": "http://prowlarr:9696", "api_key": "k"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    indexers.TESTS.clear()
    indexers.reset_health()
    calls = []

    def handler(req):
        calls.append((req.method, req.url.path))
        if req.method == "GET" and req.url.path.startswith("/api/v1/indexer/"):
            iid = int(req.url.path.rsplit("/", 1)[1])
            return httpx.Response(200, json={"id": iid, "name": f"I{iid}"})
        if req.url.path == "/api/v1/indexer/test":
            if json.loads(req.content)["id"] == 2:
                return httpx.Response(400, json=[{"propertyName": "", "errorMessage": "Unable to connect to indexer"}])
            return httpx.Response(200, json={})
        return httpx.Response(404)
    real = httpx.AsyncClient
    monkeypatch.setattr(indexers.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    yield calls


IDX = [{"name": "TPB", "url": "x", "id": 1, "source": "prowlarr"},
       {"name": "Broken", "url": "y", "id": 2, "source": "prowlarr"}]


def test_prowlarr_test_results_and_reason():
    out = asyncio.run(indexers.test_many(IDX, P))
    assert out["TPB"]["ok"] is True and out["TPB"]["error"] is None
    assert out["Broken"]["ok"] is False and out["Broken"]["error"] == "Unable to connect to indexer"


def test_passing_test_unpauses(clean):
    indexers.HEALTH["TPB"] = {"ok": 0, "fail": 3, "streak": 3, "skip_until": time.time() + 999}
    assert indexers.skipped("TPB")
    asyncio.run(indexers.test_many(IDX[:1], P))
    assert not indexers.skipped("TPB")


def test_recent_test_reused_unless_fresh(clean):
    asyncio.run(indexers.test_many(IDX[:1], P))
    n = len(clean)
    asyncio.run(indexers.test_many(IDX[:1], P, fresh=False))
    assert len(clean) == n                       # reused, no new call to Prowlarr
    asyncio.run(indexers.test_many(IDX[:1], P, fresh=True))
    assert len(clean) > n


def test_failures_parsing():
    assert indexers._failures('[{"errorMessage":"a"},{"errorMessage":"b"}]') == "a; b"
    assert indexers._failures('{"message":"nope"}') == "nope"
    assert indexers._failures("not json") is None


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
    assert [x["test"]["ok"] if x["test"] else None for x in h["indexers"]] == [None, False]
