"""Tests for the MCP server as an agent host sees it."""

import json
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from frugal_mcp.assist.client import OpenAiClient
from frugal_mcp.assist.reader import Reader
from frugal_mcp.budget import estimate_tokens
from frugal_mcp.config import AssistSettings
from frugal_mcp.ledger import Ledger
from frugal_mcp.server import INSTRUCTIONS, build_server
from frugal_mcp.workspace import Workspace
from tests.conftest import FakeChatApi, sse

# What the tools cost in every request of every session. Raise it only for something that
# saves more than it adds.
MAX_DEFINITION_TOKENS = 900


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    """An empty ledger."""
    return Ledger(tmp_path / "usage.jsonl")


@pytest.fixture
def server(ledger: Ledger, client: OpenAiClient, settings: AssistSettings) -> MCPServer:
    """The server with every tool."""
    return build_server(ledger, Reader(client, settings))


async def call(
    server: MCPServer, workspace: Workspace, tool: str, **arguments: Any
) -> CallToolResult:
    """Call a tool the way Goose does, with the session's directory in the metadata."""
    async with Client(server) as host:
        return await host.call_tool(
            tool, arguments, meta={"agent-working-dir": str(workspace.root)}
        )


def text(result: CallToolResult) -> str:
    (content,) = result.content
    assert isinstance(content, TextContent)
    return content.text


@pytest.mark.parametrize(
    ("tool", "arguments", "start"),
    [
        ("search", {"pattern": "def build", "glob": "*.py"}, "2 matches in 2 files\napp/urls.py"),
        ("symbol", {"name": "build"}, "function build  app/urls.py:1-2"),
        ("outline", {"path": "app/web.py"}, "app/web.py, 18 lines\n4-12 class Site"),
        ("digest", {"path": "README.md"}, "README.md: 11 lines, 0 with errors"),
        ("ask", {"question": "?", "paths": ["README.md"]}, "fine"),
    ],
)
async def test_every_tool(
    server: MCPServer,
    workspace: Workspace,
    ledger: Ledger,
    tool: str,
    arguments: dict[str, Any],
    start: str,
) -> None:
    result = await call(server, workspace, tool, **arguments)
    assert not result.is_error
    assert text(result).startswith(start)
    # The same content as JSON would cost the agent twice.
    assert result.structured_content is None
    assert ledger.totals()[tool].calls == 1


async def test_ask_passes_everything_on(
    server: MCPServer, workspace: Workspace, chat_api: FakeChatApi
) -> None:
    chat_api.reply = lambda _: sse('{"a":1}')
    result = await call(server, workspace, "ask", question="q", text="t", json_shape='{"a":0}')
    assert text(result) == '{"a":1}'
    assert "=== text ===\n1: t" in chat_api.prompts()[0]


async def test_errors_tell_the_agent_what_to_do(
    server: MCPServer, workspace: Workspace, ledger: Ledger
) -> None:
    result = await call(server, workspace, "outline", path="nope.py")
    assert result.is_error
    assert "No such file or directory: nope.py" in text(result)
    assert ledger.totals() == {}


async def test_there_is_no_ask_tool_without_models(ledger: Ledger) -> None:
    names = [tool.name for tool in await build_server(ledger).list_tools()]
    assert names == ["search", "symbol", "outline", "digest"]


async def test_tools_only_read(server: MCPServer) -> None:
    tools = {tool.name: tool.annotations for tool in await server.list_tools()}
    assert all(hints and hints.read_only_hint for hints in tools.values())
    assert [name for name, hints in tools.items() if hints and hints.open_world_hint] == ["ask"]


async def test_definitions_stay_small(server: MCPServer) -> None:
    definitions = [
        json.dumps([tool.name, tool.description, tool.input_schema])
        for tool in await server.list_tools()
    ]
    # Not every model follows references inside a schema.
    assert not any("$ref" in definition for definition in definitions)
    assert estimate_tokens(INSTRUCTIONS + "".join(definitions)) <= MAX_DEFINITION_TOKENS
