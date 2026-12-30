"""Test of the real server process, started and spoken to as an agent host does it."""

import os
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import TextContent

from frugal_mcp.workspace import Workspace


async def test_server_process(workspace: Workspace) -> None:
    (workspace.root / "é.txt").write_text("naïve →\n", encoding="utf-8", newline="\n")
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "frugal_mcp", "serve"],
        env=dict(os.environ),
        cwd=workspace.root,
    )
    async with stdio_client(parameters) as streams, ClientSession(*streams) as host:
        await host.initialize()
        result = await host.call_tool("search", {"pattern": "naïve"})
    (content,) = result.content
    assert isinstance(content, TextContent)
    assert content.text == "é.txt\n1: naïve →"
