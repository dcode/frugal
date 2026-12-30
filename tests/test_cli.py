"""Tests for the command line."""

import runpy
from pathlib import Path

import httpx
import pytest
from mcp.server.mcpserver import MCPServer

from frugal_mcp import __version__, cli
from frugal_mcp.cli import main, run_doctor, serve_stdio
from frugal_mcp.config import AssistSettings, Config, config_path
from frugal_mcp.ledger import Ledger, ledger_path
from frugal_mcp.report import Report
from tests.conftest import FakeChatApi, sse

CONFIG = """\
[assist]
base_url = "https://llm.example.com/v1"
[[assist.models]]
name = "large"
vision = true
[[assist.models]]
name = "small"
"""


@pytest.fixture
def config() -> Path:
    """A configuration file in the place where it is looked for."""
    path = config_path()
    path.parent.mkdir(parents=True)
    path.write_text(CONFIG, encoding="utf-8", newline="\n")
    return path


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Records the tools of each server that is run, in place of running it."""
    runs: list[list[str]] = []

    async def run(self: MCPServer) -> None:
        runs.append([tool.name for tool in await self.list_tools()])

    monkeypatch.setattr(MCPServer, "run_stdio_async", run)
    return runs


def run_cli(*arguments: str) -> int | str | None:
    with pytest.raises(SystemExit) as caught:
        main(arguments)
    return caught.value.code


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_cli("--version") == 0
    assert __version__ in capsys.readouterr().out


def test_module_entry_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["frugal-mcp", "--version"])
    with pytest.raises(SystemExit):
        runpy.run_module("frugal_mcp", run_name="__main__")
    assert __version__ in capsys.readouterr().out


def test_serve_without_configuration(served: list[list[str]]) -> None:
    assert not run_cli("serve")
    assert served == [["search", "symbol", "outline", "digest"]]


@pytest.mark.usefixtures("config")
def test_serve_with_assist_models(served: list[list[str]]) -> None:
    assert not run_cli("serve")
    assert served == [["search", "symbol", "outline", "digest", "ask"]]


@pytest.mark.usefixtures("config")
def test_starting_does_not_touch_the_keychain(
    served: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    # It may show a prompt, and hosts drop a server that is slow to answer.
    monkeypatch.setattr("keyring.get_password", lambda *_: pytest.fail("keychain was read"))
    assert not run_cli("serve")
    assert "ask" in served[0]


def test_a_broken_configuration_only_costs_the_ask_tool(
    config: Path, served: list[list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    config.write_text("oops", encoding="utf-8", newline="\n")
    assert not run_cli("serve")
    assert served == [["search", "symbol", "outline", "digest"]]
    captured = capsys.readouterr()
    assert "starting without the ask tool" in captured.err
    # The protocol runs on stdout.
    assert captured.out == ""


async def test_connections_are_closed_when_the_server_stops(
    settings: AssistSettings, monkeypatch: pytest.MonkeyPatch, chat_api: FakeChatApi
) -> None:
    closed = []

    async def fail(self: MCPServer) -> None:
        raise RuntimeError("host went away")

    async def close(self: cli.OpenAiClient) -> None:
        closed.append(True)

    monkeypatch.setattr(MCPServer, "run_stdio_async", fail)
    monkeypatch.setattr(cli.OpenAiClient, "aclose", close)
    with pytest.raises(RuntimeError, match="went away"):
        await serve_stdio(Config(assist=settings), chat_api.transport)
    assert closed


def test_doctor_without_configuration(capsys: pytest.CaptureFixture[str]) -> None:
    assert not run_cli("doctor")
    out = capsys.readouterr().out
    assert "(not there; using defaults)" in out
    assert "no models configured" in out
    assert "tokens of tool definitions" in out


@pytest.mark.usefixtures("config")
def test_doctor_never_shows_the_key(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not run_cli("doctor")
    assert "API key not found" in capsys.readouterr().out
    monkeypatch.setenv("FRUGAL_MCP_API_KEY", "sk-private")
    assert not run_cli("doctor")
    out = capsys.readouterr().out
    assert "API key found" in out
    assert "  - large (32,000 tokens, vision)\n  - small (32,000 tokens)\n" in out
    assert "sk-private" not in out


@pytest.mark.usefixtures("config")
async def test_doctor_pings_each_model(
    capsys: pytest.CaptureFixture[str], chat_api: FakeChatApi
) -> None:
    chat_api.reply = lambda body: sse("OK") if body["model"] == "large" else httpx.Response(500)
    await run_doctor(ping=True, transport=chat_api.transport)
    out = capsys.readouterr().out
    assert "large (32,000 tokens, vision): answered in" in out
    assert "small (32,000 tokens): FAILED, HTTP 500" in out


async def _record() -> None:
    ledger = Ledger(ledger_path())
    await ledger.record("search", Report("x" * 3600, baseline=3000))
    await ledger.record("ask", Report("x" * 360, baseline=9000, assist_tokens=9500))


def test_stats(capsys: pytest.CaptureFixture[str]) -> None:
    assert not run_cli("stats")
    assert capsys.readouterr().out == "No tool calls in the last 30 days.\n"
    cli.asyncio.run(_record())
    assert not run_cli("stats", "--days", "1")
    rows = [line.split() for line in capsys.readouterr().out.splitlines()[1:4]]
    assert rows == [
        ["ask", "1", "100", "9,000", "8,900", "9,500"],
        ["search", "1", "1,000", "3,000", "2,000", "0"],
        ["total", "2", "1,100", "12,000", "10,900", "9,500"],
    ]


@pytest.mark.usefixtures("config")
def test_set_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    saved: list[tuple[str, ...]] = []
    monkeypatch.setattr("keyring.set_password", lambda *entry: saved.append(entry))
    monkeypatch.setattr("getpass.getpass", lambda prompt: " k ")
    assert not run_cli("set-key")
    assert saved == [("frugal-mcp", "llm.example.com", "k")]
    assert capsys.readouterr().out == "Saved.\n"
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    assert run_cli("set-key") == "frugal-mcp: No key entered; nothing was saved."


def test_set_key_needs_to_know_the_api() -> None:
    assert "Add an [assist] section" in str(run_cli("set-key"))
