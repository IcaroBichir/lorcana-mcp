"""Shared test fixtures."""
from __future__ import annotations

import pytest

from lorcana_mcp import cache, update_check


@pytest.fixture(autouse=True)
def _no_update_check(monkeypatch):
    """Disable the PyPI update check for every test by default.

    It is opt-out via an env var, and opting out short-circuits before any
    cache read, thread spawn, or network call — so no test accidentally
    fetches from pypi.org or leaves a background thread running.
    `test_update_check.py` opts back in explicitly where it needs to.
    """
    monkeypatch.setenv(update_check.OPT_OUT_ENV, "1")


@pytest.fixture(autouse=True)
def _isolated_downloads(tmp_path_factory, monkeypatch):
    """No test may read or write the user's own cache, or use the network."""
    folder = tmp_path_factory.mktemp("cache")
    monkeypatch.setattr(cache, "_CACHE_DIR", folder)
    monkeypatch.setattr(cache, "_CACHE_FILE", folder / "card_data.json")
    monkeypatch.setattr(cache, "_memory", {})

    def no_network(request, *args, **kwargs):
        raise AssertionError(f"test tried to download {getattr(request, 'full_url', request)}")

    monkeypatch.setattr("urllib.request.urlopen", no_network)
