"""Release metadata stays in step with the server (no network)."""
from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path

from lorcana_mcp.server import mcp

_ROOT = Path(__file__).parent.parent


def _read(path: str) -> dict:
    text = (_ROOT / path).read_text(encoding="utf-8")
    return tomllib.loads(text) if path.endswith(".toml") else json.loads(text)


def test_desktop_manifest_lists_every_registered_tool():
    listed = [t["name"] for t in _read("packaging/mcpb/manifest.json")["tools"]]
    registered = {t.name for t in asyncio.run(mcp.list_tools())}
    assert sorted(listed) == sorted(registered)


def test_version_fields_agree():
    version = _read("pyproject.toml")["project"]["version"]
    server = _read("server.json")
    bundle = _read("packaging/mcpb/pyproject.toml")["project"]
    assert server["version"] == version
    assert server["packages"][0]["version"] == version
    assert bundle["version"] == version
    assert f"lorcana-mcp=={version}" in bundle["dependencies"]
    assert _read("packaging/mcpb/manifest.json")["version"] == version
