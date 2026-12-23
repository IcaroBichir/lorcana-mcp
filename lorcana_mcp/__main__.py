from __future__ import annotations

import sys

import click
from importlib.metadata import version as _pkg_version


def _stdin_is_terminal() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


@click.group(invoke_without_command=True)
@click.version_option(version=_pkg_version("lorcana-mcp"), prog_name="lorcana-mcp")
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Lorcana MCP server — connect Claude to your Disney Lorcana collection.

    With no command, starts the server (same as `serve`).
    """
    if ctx.invoked_subcommand is None:
        if _stdin_is_terminal():
            # stderr only: stdout carries the MCP protocol.
            click.echo(
                "lorcana-mcp: server is waiting for an MCP client. "
                "Run `lorcana-mcp --help` to list commands (Ctrl-D to quit).",
                err=True,
            )
        ctx.invoke(serve)


@cli.command()
def serve() -> None:
    """Start the MCP server (stdio transport for Claude)."""
    from .server import main

    main()


@cli.group()
def cache() -> None:
    """Inspect or manage the local API response cache."""


@cache.command("stats")
def cache_stats() -> None:
    """Show cache entry count, expiry status, and file size."""
    from . import cache as c

    s = c.stats()
    click.echo(f"Entries:  {s['entries']} total, {s['expired']} expired")
    click.echo(f"Size:     {s['size_bytes'] / 1024:.1f} KB")
    click.echo("TTL:      24 hours (card data refreshes daily)")


@cache.command("clear")
def cache_clear() -> None:
    """Delete all cached API responses (forces fresh fetch on next run)."""
    from . import cache as c

    count = c.clear()
    click.echo(f"Cleared {count} cache entries.")


if __name__ == "__main__":
    cli()
