"""File-based cache for downloaded card data (~/.cache/lorcana-mcp/entries/).

Each key is its own JSON file, replaced atomically, so several servers can
share the directory and a damaged file only costs its own key. Parsed data
also stays in memory until its file changes: repeated get() calls return the
same object, so callers must not modify it.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

_CACHE_DIR = Path.home() / ".cache" / "lorcana-mcp"
# Single file used up to v2.11.1. Never read for data any more; stats() and
# clear() still cover it.
_CACHE_FILE = _CACHE_DIR / "card_data.json"
_TTL = 86_400  # 24 hours — card data is stable within a day
SHORT_TTL = 600  # 10 minutes — for stand-in data that should be retried soon

# file path -> (file signature when read or written, entry)
_memory: dict[Path, tuple[tuple | None, dict]] = {}
_write_warned = False


def _entries_dir() -> Path:
    return _CACHE_DIR / "entries"


def _path(key: str) -> Path:
    return _entries_dir() / f"{quote(key, safe='')}.json"


def _signature(path: Path) -> tuple | None:
    """Changes whenever the file is replaced; None if there is no file."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino


def _read_entry(path: Path) -> dict | None:
    """The entry stored in one file, or None if it's missing or damaged."""
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
        float(entry["ts"]), float(entry["ttl"]), entry["cards"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return entry


def _load(path: Path) -> dict | None:
    """Like _read_entry, but parses the file only when it has changed."""
    signature = _signature(path)
    held = _memory.get(path)
    if held and held[0] == signature:
        return held[1]
    entry = _read_entry(path) if signature else None
    if entry is None:
        _memory.pop(path, None)
    else:
        _memory[path] = (signature, entry)
    return entry


def now() -> float:
    return time.time()


def _expired(entry: dict) -> bool:
    return now() - entry["ts"] > entry["ttl"]


def _write_file(path: Path, text: str) -> None:
    """Write to a temp file and move it into place, so that readers and other
    servers never see a half-written entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def get(key: str, allow_expired: bool = False) -> dict | list | None:
    """The cached data, or None if it's missing or expired. With
    allow_expired, return it however old it is."""
    entry = _load(_path(key))
    if entry is None or (_expired(entry) and not allow_expired):
        return None
    return entry["cards"]


def saved_at(key: str) -> float | None:
    """When the cached data was downloaded (Unix time), or None if missing."""
    entry = _load(_path(key))
    return entry["ts"] if entry else None


def set(key: str, cards: dict | list, ttl: float | None = None,
        saved_at: float | None = None) -> None:
    """Store data for `ttl` seconds from now (default 24h). Pass `saved_at`
    when the data itself is older than this call. If the directory can't be
    written, the data is still kept in memory for this process."""
    global _write_warned
    path = _path(key)
    ts = now() if saved_at is None else saved_at
    entry = {"ts": ts, "ttl": now() - ts + (_TTL if ttl is None else ttl), "cards": cards}
    try:
        _write_file(path, json.dumps(entry))
    except OSError as e:
        if not _write_warned:
            print(f"[lorcana-mcp] Can't write the cache in {_CACHE_DIR} ({e}); "
                  "keeping data in memory only.", file=sys.stderr, flush=True)
            _write_warned = True
    _memory[path] = (_signature(path), entry)


def _entry_files() -> list[Path]:
    return sorted(_entries_dir().glob("*.json"))


def _read_old_file() -> dict:
    """Entries in the pre-2.11.2 single cache file ({} if absent or damaged)."""
    try:
        data = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _delete(path: Path) -> bool:
    """Delete one file. False (with a warning) if that isn't allowed."""
    try:
        path.unlink(missing_ok=True)
    except NotADirectoryError:
        pass  # the cache folder itself doesn't exist
    except OSError as e:
        print(f"[lorcana-mcp] Can't delete {path} ({e}).", file=sys.stderr, flush=True)
        return False
    return True


def clear() -> int:
    """Delete every entry, the old single cache file included. Returns how
    many entries were removed."""
    old = len(_read_old_file())
    count = sum(_delete(path) for path in _entry_files())
    for path in _entries_dir().glob("*.tmp"):
        _delete(path)
    if _delete(_CACHE_FILE):
        count += old
    _memory.clear()
    return count


def stats() -> dict:
    """Entry count, expired count and total size, the old single cache file
    included. Damaged entries and old-file entries count as expired, because
    neither is used."""
    files = _entry_files()
    entries = [_read_entry(p) for p in files]
    old = len(_read_old_file())
    sizes = [sig[1] for sig in map(_signature, [*files, _CACHE_FILE]) if sig]
    return {
        "entries": len(files) + old,
        "expired": sum(1 for e in entries if e is None or _expired(e)) + old,
        "size_bytes": sum(sizes),
    }
