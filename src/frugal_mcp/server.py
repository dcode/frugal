"""Assembles the MCP server."""

from mcp.server.mcpserver import MCPServer

from frugal_mcp import __version__
from frugal_mcp.assist.reader import Reader
from frugal_mcp.ledger import Ledger
from frugal_mcp.tools import register_tools

# Part of the system prompt of every session: only what the tool descriptions cannot say.
INSTRUCTIONS = (
    "These tools return less text than shell commands for the same job. Prefer them to grep, "
    "cat and find; outline a file or look up a symbol before reading a whole file."
)


def build_server(ledger: Ledger, reader: Reader | None = None) -> MCPServer:
    """Create the MCP server with every tool registered.

    Args:
        ledger: Records what each call returned and saved.
        reader: Answers questions with assist models, if any are configured.

    Returns:
        The server, ready to run.
    """
    server = MCPServer("frugal-mcp", instructions=INSTRUCTIONS, version=__version__)
    register_tools(server, ledger, reader)
    return server
