import pytest


@pytest.fixture(autouse=True)
def _cycle_knows_torrents():
    """Unsorted waits until the worker cycle has read qBittorrent's torrent list; tests that call
    unsorted_pass directly start from a cycle with no torrents."""
    from app import processor
    processor._active.update(ok=True, paths=[])
    yield
