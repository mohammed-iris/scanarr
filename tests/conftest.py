import pytest


@pytest.fixture(autouse=True)
def _cycle_knows_torrents():
    """Unsorted waits until the worker cycle has read qBittorrent's torrent list; tests that call
    unsorted_pass directly start from a cycle with no torrents."""
    from app import processor
    processor._active.update(ok=True, paths=[])
    yield


@pytest.fixture(autouse=True)
def _automatic_moves(monkeypatch):
    """Most tests check the automatic mode (files are moved straight away). The default for users is
    "Ask me first" (approve_moves); tests for that mode turn it back on themselves."""
    from app import config
    monkeypatch.setitem(config.DEFAULTS, "approve_moves", False)
    yield


@pytest.fixture(autouse=True)
def _no_network_lookups(monkeypatch):
    """Wikidata, TVmaze and OMDb are real web services: tests use fakes instead."""
    from app import matcher
    matcher._CACHE.clear()
    for cls in (matcher.WikidataSource, matcher.TVmazeSource, matcher.OMDbSource):
        monkeypatch.setattr(cls, "_search", lambda self, *a, **k: [])
    yield
