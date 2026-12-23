"""Tests for the CLI entry point and the registry metadata (no network)."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from lorcana_mcp.__main__ import cli

_ROOT = Path(__file__).parent.parent


def test_no_arguments_starts_the_server():
    with patch("lorcana_mcp.server.main") as main:
        result = CliRunner().invoke(cli, [])
    assert result.exit_code == 0
    main.assert_called_once_with()


def test_serve_starts_the_server():
    with patch("lorcana_mcp.server.main") as main:
        CliRunner().invoke(cli, ["serve"])
    main.assert_called_once_with()


def test_help_and_subcommands_do_not_start_the_server():
    with patch("lorcana_mcp.server.main") as main, \
         patch("lorcana_mcp.cache.stats", return_value={"entries": 0, "expired": 0, "size_bytes": 0}):
        assert "Commands:" in CliRunner().invoke(cli, ["--help"]).output
        assert CliRunner().invoke(cli, ["cache", "stats"]).exit_code == 0
    main.assert_not_called()


def test_registry_entry_tells_clients_to_pass_serve():
    server = json.loads((_ROOT / "server.json").read_text(encoding="utf-8"))
    package = server["packages"][0]
    assert package["packageArguments"] == [{"type": "positional", "value": "serve"}]
    assert not {"runtime", "command", "installInstructions"} & package.keys()


@pytest.mark.parametrize("is_terminal", [True, False])
def test_waiting_note_only_in_a_terminal_and_only_on_stderr(is_terminal):
    with patch("lorcana_mcp.server.main") as main, \
         patch("lorcana_mcp.__main__._stdin_is_terminal", return_value=is_terminal):
        result = CliRunner().invoke(cli, [])
    assert ("waiting for an MCP client" in result.stderr) is is_terminal
    assert result.stdout == ""
    main.assert_called_once_with()
