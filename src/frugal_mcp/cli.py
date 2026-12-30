"""Command-line entry point: run the MCP server, and check on it."""

import asyncio
import getpass
import json
import sys
import time
from collections.abc import Sequence
from functools import partial
from pathlib import Path
from typing import Annotated

import httpx
from cyclopts import App, Parameter

from frugal_mcp import __version__
from frugal_mcp.assist.client import OpenAiClient, Prompt
from frugal_mcp.assist.reader import Reader
from frugal_mcp.budget import estimate_tokens
from frugal_mcp.config import (
    AssistSettings,
    Config,
    config_path,
    find_api_key,
    load_config,
    store_api_key,
)
from frugal_mcp.errors import AssistError, ConfigError, FrugalMcpError
from frugal_mcp.ledger import Ledger, Totals, ledger_path
from frugal_mcp.logs import LogLevel, configure_logging
from frugal_mcp.server import INSTRUCTIONS, build_server

app = App(
    name="frugal-mcp",
    help="Token-frugal search, symbol lookup, log digests and free-model reading for agents.",
    version=__version__,
)


async def serve_stdio(config: Config, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Run the MCP server over stdio until the client disconnects.

    Args:
        config: The configuration.
        transport: Replacement HTTP transport, used by tests.
    """
    ledger = Ledger(ledger_path())
    if config.assist is None:
        await build_server(ledger).run_stdio_async()
        return
    # The keychain is left alone until `ask` needs the key. It can stop to ask the user for
    # permission, and hosts drop a server that does not answer within seconds.
    client = OpenAiClient(config.assist, partial(find_api_key, config.assist), transport)
    try:
        await build_server(ledger, Reader(client, config.assist)).run_stdio_async()
    finally:
        await client.aclose()


@app.command
def serve(*, log_level: LogLevel = "warning") -> None:
    """Run the MCP server over stdio. Agent hosts start this command.

    Args:
        log_level: Lowest log level written to stderr.
    """
    configure_logging(log_level)
    try:
        config = load_config(config_path())
    except ConfigError as exc:
        # The local tools need no configuration. Losing them, and leaving the user to find out
        # why in the host's logs, would be worse than starting without `ask`.
        print(f"frugal-mcp: starting without the ask tool: {exc}", file=sys.stderr)
        config = Config()
    asyncio.run(serve_stdio(config))


@app.command
def doctor(*, ping: Annotated[bool, Parameter(negative=())] = False) -> None:
    """Show the configuration in use, and what the tools cost in every session.

    Args:
        ping: Also send a short prompt to each assist model.
    """
    asyncio.run(run_doctor(ping=ping))


async def run_doctor(*, ping: bool, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Print the diagnosis.

    Args:
        ping: Also send a short prompt to each assist model.
        transport: Replacement HTTP transport, used by tests.
    """
    path = config_path()
    config = load_config(path)
    print(f"frugal-mcp {__version__}, Python {sys.version.split()[0]}")
    print(f"python:  {_python()}")
    print(f"config:  {path}{'' if path.exists() else ' (not there; using defaults)'}")
    print(f"usage:   {ledger_path()}")
    settings = config.assist
    if settings is None:
        print("assist:  no models configured, so there is no ask tool")
        print(f"cost:    about {await definition_tokens(None)} tokens of tool definitions")
        return
    key = find_api_key(settings)
    client = OpenAiClient(settings, lambda: key, transport)
    try:
        print(f"assist:  {settings.base_url}, API key {'found' if key else 'not found'}")
        for model in settings.models:
            status = ""
            if ping:
                started = time.monotonic()
                try:
                    await client.ask_model(model, Prompt("Be brief.", "Reply with OK."))
                    status = f": answered in {time.monotonic() - started:.1f} s"
                except AssistError as exc:
                    status = f": FAILED, {exc}"
            vision = ", vision" if model.vision else ""
            print(f"  - {model.name} ({model.context_tokens:,} tokens{vision}){status}")
        cost = await definition_tokens(Reader(client, settings))
        print(f"cost:    about {cost} tokens of tool definitions")
    finally:
        await client.aclose()


def _python() -> Path:
    """Find the executable behind any links. macOS grants access to the keychain to that one."""
    return Path(sys.executable).resolve()


async def definition_tokens(reader: Reader | None) -> int:
    """Estimate what the tools add to every request before they are used.

    Args:
        reader: Whether the ``ask`` tool is included.

    Returns:
        Estimated tokens of the definitions and the server's instructions.
    """
    tools = await build_server(Ledger(ledger_path()), reader).list_tools()
    definitions = [
        json.dumps([tool.name, tool.description, tool.input_schema], separators=(",", ":"))
        for tool in tools
    ]
    return estimate_tokens(INSTRUCTIONS + "".join(definitions))


@app.command
def stats(*, days: int = 30) -> None:
    """Show how many tokens the tools have saved, by estimate.

    Args:
        days: How far back to look.
    """
    totals = Ledger(ledger_path()).totals(since=time.time() - days * 86_400)
    if not totals:
        print(f"No tool calls in the last {days} days.")
        return
    print(_row("tool", "calls", "returned", "alternative", "saved", "assist read"))
    everything = Totals()
    for name, tool in sorted(totals.items(), key=lambda item: -item[1].saved):
        print(_totals_row(name, tool))
        everything.calls += tool.calls
        everything.returned += tool.returned
        everything.baseline += tool.baseline
        everything.assist += tool.assist
    print(_totals_row("total", everything))
    print(
        "\nEstimated tokens. The alternative is plain rg output for search and symbol refs, and "
        "reading\nthe whole file for the others, each cut at 50 KB as Goose's shell does."
    )


def _row(name: str, *cells: object) -> str:
    return f"{name:<8}" + "".join(f"{cell:>13}" for cell in cells)


def _totals_row(name: str, totals: Totals) -> str:
    numbers = (totals.calls, totals.returned, totals.baseline, totals.saved, totals.assist)
    return _row(name, *(f"{number:,}" for number in numbers))


@app.command
def set_key() -> None:
    """Save the assist API key in the system keychain, for hosts that hide shell variables."""
    settings = _assist_settings()
    key = getpass.getpass(f"API key for {settings.keyring_user}: ").strip()
    if not key:
        raise ConfigError("No key entered; nothing was saved.")
    store_api_key(settings, key)
    print("Saved.")


def _assist_settings() -> AssistSettings:
    path = config_path()
    settings = load_config(path).assist
    if settings is None:
        raise ConfigError(f"Add an [assist] section to {path} first; see config.example.toml.")
    return settings


def main(argv: Sequence[str] | None = None) -> None:
    """Run the command line and exit with its status.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.
    """
    try:
        app(sys.argv[1:] if argv is None else argv)
    except FrugalMcpError as exc:
        sys.exit(f"frugal-mcp: {exc}")
