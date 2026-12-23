"""Tests for cache.py."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    """Redirect cache I/O to a temp directory for every test."""
    cf = tmp_path / "test_cache.json"
    monkeypatch.setattr("lorcana_mcp.cache._CACHE_DIR", tmp_path)
    monkeypatch.setattr("lorcana_mcp.cache._CACHE_FILE", cf)
    monkeypatch.setattr("lorcana_mcp.cache._memory", {})


# ── get / set round-trip ───────────────────────────────────────────────────────

def test_set_get_list():
    from lorcana_mcp import cache as c
    c.set("key", [{"a": 1}, {"b": 2}])
    assert c.get("key") == [{"a": 1}, {"b": 2}]


def test_get_missing_key_returns_none():
    from lorcana_mcp import cache as c
    assert c.get("does_not_exist") is None


def test_two_keys_are_independent():
    from lorcana_mcp import cache as c
    c.set("k1", [1])
    c.set("k2", [2])
    assert c.get("k1") == [1]
    assert c.get("k2") == [2]


def test_overwrite_key():
    from lorcana_mcp import cache as c
    c.set("k", [1, 2, 3])
    c.set("k", [9, 8, 7])
    assert c.get("k") == [9, 8, 7]


# ── TTL expiry ─────────────────────────────────────────────────────────────────

def test_get_returns_none_after_ttl_expired():
    from lorcana_mcp import cache as c
    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0
        c.set("expiring", [1, 2])
    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0 + 86_401  # just past 24h
        assert c.get("expiring") is None


def test_get_returns_value_before_ttl():
    from lorcana_mcp import cache as c
    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0
        c.set("fresh", [42])
    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0 + 3_600  # 1 hour later
        assert c.get("fresh") == [42]


# ── clear ──────────────────────────────────────────────────────────────────────

def test_clear_returns_count():
    from lorcana_mcp import cache as c
    c.set("a", [1])
    c.set("b", [2])
    c.set("d", [3])
    assert c.clear() == 3


def test_clear_on_empty_returns_zero():
    from lorcana_mcp import cache as c
    assert c.clear() == 0


def test_clear_removes_all_entries():
    from lorcana_mcp import cache as c
    c.set("x", [1])
    c.clear()
    assert c.get("x") is None


# ── stats ──────────────────────────────────────────────────────────────────────

def test_stats_keys():
    from lorcana_mcp import cache as c
    s = c.stats()
    assert set(s.keys()) == {"entries", "expired", "size_bytes"}


def test_stats_empty_cache():
    from lorcana_mcp import cache as c
    s = c.stats()
    assert s["entries"] == 0
    assert s["expired"] == 0
    assert s["size_bytes"] == 0


def test_stats_counts_expired():
    from lorcana_mcp import cache as c
    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0
        c.set("live", [1])
        c.set("dead", [2])

    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0 + 86_401
        s = c.stats()

    assert s["entries"] == 2
    assert s["expired"] == 2


# ── one file per key ───────────────────────────────────────────────────────────

def _forget_memory():
    from lorcana_mcp import cache as c
    c._memory.clear()


def test_damaged_file_only_loses_its_own_key():
    from lorcana_mcp import cache as c
    c.set("good", [1])
    c.set("bad", [2])
    c._path("bad").write_text('{"ts": 1, "ca')
    assert c.get("bad") is None
    c.set("new", [3])
    _forget_memory()
    assert c.get("good") == [1]
    assert c.get("new") == [3]


def test_two_processes_writing_do_not_lose_entries(tmp_path):
    from lorcana_mcp import cache as c
    script = (
        "import sys; from pathlib import Path; from lorcana_mcp import cache as c\n"
        "c._CACHE_DIR = Path(sys.argv[1])\n"
        "for i in range(10): c.set(f'{sys.argv[2]}{i}', [i] * 5000)\n"
    )
    root = str(Path(__file__).parent.parent)
    procs = [subprocess.Popen([sys.executable, "-B", "-c", script, str(tmp_path), name], cwd=root)
             for name in "ab"]
    assert [p.wait() for p in procs] == [0, 0]
    assert c.stats()["entries"] == 20
    assert all(c.get(f"{name}{i}") == [i] * 5000 for name in "ab" for i in range(10))


def test_no_temp_files_left_behind():
    from lorcana_mcp import cache as c
    c.set("k", [1])
    assert [p.name for p in c._entries_dir().iterdir()] == ["k.json"]


# ── in-memory copy ─────────────────────────────────────────────────────────────

def test_unchanged_file_is_parsed_once_and_returns_same_object():
    from lorcana_mcp import cache as c
    c.set("k", [{"a": 1}])
    _forget_memory()
    with patch("lorcana_mcp.cache._read_entry", wraps=c._read_entry) as read:
        first = c.get("k")
        assert c.get("k") is first
    assert read.call_count == 1


def test_set_then_get_returns_same_object():
    from lorcana_mcp import cache as c
    data = [{"a": 1}]
    c.set("k", data)
    assert c.get("k") is data


def test_change_by_another_process_is_picked_up():
    from lorcana_mcp import cache as c
    c.set("k", ["old"])
    path = c._path("k")
    entry = json.loads(path.read_text())
    c._write_file(path, json.dumps({**entry, "cards": ["new"]}))
    assert c.get("k") == ["new"]


def test_file_removed_by_another_process_is_a_miss():
    from lorcana_mcp import cache as c
    c.set("k", [1])
    c._path("k").unlink()
    assert c.get("k") is None


# ── unwritable directory ───────────────────────────────────────────────────────

def test_unwritable_directory_keeps_data_in_memory(monkeypatch, capsys):
    from lorcana_mcp import cache as c
    monkeypatch.setattr(c, "_CACHE_DIR", Path("/dev/null/x"))
    monkeypatch.setattr(c, "_CACHE_FILE", Path("/dev/null/x/card_data.json"))
    monkeypatch.setattr(c, "_write_warned", False)
    c.set("a", [1])
    c.set("b", [2])
    assert c.get("a") == [1]
    assert c.get("b") == [2]
    assert capsys.readouterr().err.count("Can't write the cache") == 1
    assert c.stats()["entries"] == 0
    assert c.clear() == 0


# ── ttl / allow_expired ────────────────────────────────────────────────────────

def test_custom_ttl_and_allow_expired():
    from lorcana_mcp import cache as c
    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0
        c.set("short", [1], ttl=c.SHORT_TTL)
        t.time.return_value += c.SHORT_TTL - 1
        assert c.get("short") == [1]
        t.time.return_value += 2
        assert c.get("short") is None
        assert c.get("short", allow_expired=True) == [1]


def test_saved_at_keeps_the_age_of_older_data():
    from lorcana_mcp import cache as c
    with patch("lorcana_mcp.cache.time") as t:
        t.time.return_value = 1_000_000.0
        c.set("old", [1], ttl=c.SHORT_TTL, saved_at=5_000.0)
        assert c.saved_at("old") == 5_000.0
        t.time.return_value += c.SHORT_TTL - 1
        assert c.get("old") == [1]
        t.time.return_value += 2
        assert c.get("old") is None
    assert c.saved_at("missing") is None


def test_clear_in_a_read_only_folder_warns_instead_of_failing(capsys):
    from lorcana_mcp import cache as c
    c.set("k", [1])
    with patch.object(Path, "unlink", side_effect=PermissionError("read-only")):
        assert c.clear() == 0
    assert "Can't delete" in capsys.readouterr().err


# ── the old single-file cache ──────────────────────────────────────────────────

def test_old_single_file_is_counted_and_cleared():
    from lorcana_mcp import cache as c
    c._CACHE_FILE.write_text(json.dumps({"x": {"ts": 0, "cards": []}, "y": {"ts": 0, "cards": []}}))
    c.set("new", [1])
    s = c.stats()
    assert (s["entries"], s["expired"]) == (3, 2)
    assert s["size_bytes"] > c._CACHE_FILE.stat().st_size
    assert c.clear() == 3
    assert not c._CACHE_FILE.exists()


def test_clear_removes_damaged_old_file():
    from lorcana_mcp import cache as c
    c._CACHE_FILE.write_text("{broken")
    assert c.clear() == 0
    assert not c._CACHE_FILE.exists()
