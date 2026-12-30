"""MCP tool definitions.

The names, parameters and docstrings below are sent to the model with every request, so they
are part of what this package tries to save. ``tests/test_server.py`` limits their size.
"""

import functools
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from frugal_mcp.assist.reader import Question, Reader
from frugal_mcp.digest import digest as digest_file
from frugal_mcp.errors import FrugalMcpError
from frugal_mcp.ledger import Ledger
from frugal_mcp.report import Report
from frugal_mcp.ripgrep import Query
from frugal_mcp.search import search as search_files
from frugal_mcp.symbols.index import SymbolIndex
from frugal_mcp.symbols.views import lookup
from frugal_mcp.symbols.views import outline as outline_path
from frugal_mcp.workspace import Workspace, find_workspace

# No tool changes anything. Only `ask` reaches outside this machine.
LOCAL = ToolAnnotations(read_only_hint=True, open_world_hint=False)
REMOTE = ToolAnnotations(read_only_hint=True, open_world_hint=True)

# Not a `type` statement: that would become a `$ref` in the schema, which costs tokens and
# which not every model follows.
MaxTokens = Annotated[int, Field(ge=100, le=20_000)]


def _workspace(context: Context) -> Workspace:
    return find_workspace(context.request_context.meta)


def register_tools(server: MCPServer, ledger: Ledger, reader: Reader | None) -> None:
    """Register every tool on an MCP server.

    Args:
        server: The MCP server to add tools to.
        ledger: Records what each call returned and saved.
        reader: Answers questions with assist models; without it there is no ``ask`` tool.
    """
    index = SymbolIndex()

    def tool[**P](
        annotations: ToolAnnotations,
    ) -> Callable[[Callable[P, Awaitable[Report]]], Callable[P, Awaitable[str]]]:
        """Register a tool that returns plain text.

        Structured output would send every result twice, as text and as JSON, and repeat field
        names that tell the model nothing. Errors raised on purpose are passed to the model;
        the SDK hides the text of any other exception.
        """

        def decorate(function: Callable[P, Awaitable[Report]]) -> Callable[P, Awaitable[str]]:
            @functools.wraps(function)
            async def wrapper(*args: P.args, **kwargs: P.kwargs) -> str:
                try:
                    report = await function(*args, **kwargs)
                except FrugalMcpError as exc:
                    raise ToolError(str(exc)) from exc
                await ledger.record(getattr(function, "__name__", "tool"), report)
                return report.text

            # The SDK reads the return type from here.
            wrapper.__annotations__ = {**function.__annotations__, "return": str}
            return server.tool(annotations=annotations, structured_output=False)(wrapper)

        return decorate

    @tool(LOCAL)
    async def search(
        context: Context,
        pattern: str,
        path: str = ".",
        glob: str = "",
        ignore_case: bool = False,
        literal: bool = False,
        lines_around: Annotated[int, Field(ge=0, le=50)] = 0,
        files_only: bool = False,
        max_tokens: MaxTokens = 1500,
    ) -> Report:
        """Search files with ripgrep (regex, respects .gitignore).

        Results are thinned evenly across files to fit max_tokens.
        """
        query = Query(pattern, glob or None, ignore_case, literal, lines_around)
        return await search_files(
            _workspace(context), query, path, files_only=files_only, max_tokens=max_tokens
        )

    @tool(LOCAL)
    async def symbol(
        context: Context,
        name: str,
        want: Literal["refs", "body"] = "refs",
        path: str = ".",
        max_tokens: MaxTokens = 1500,
    ) -> Report:
        """Find a Python, Terraform or Ansible definition and its uses (refs) or source (body).

        Names: Flask.url_for, var.region, aws_instance.web, "role : task name", ...
        """
        return await lookup(index, _workspace(context), name, path, want, max_tokens)

    @tool(LOCAL)
    async def outline(context: Context, path: str, max_tokens: MaxTokens = 1500) -> Report:
        """List what a Python, Terraform, YAML or Markdown file defines, with line ranges.

        For a directory, list what each file defines.
        """
        return await outline_path(index, _workspace(context), path, max_tokens)

    @tool(LOCAL)
    async def digest(context: Context, path: str, max_tokens: MaxTokens = 1500) -> Report:
        """Condense a log file to its errors, summary and one line of each kind.

        Send noisy commands to a temporary file (`cmd > file 2>&1`), then digest it.
        """
        return await digest_file(_workspace(context), path, max_tokens)

    if reader is None:
        return

    @tool(REMOTE)
    async def ask(
        context: Context,
        question: str,
        paths: Annotated[list[str], Field(description="files, directories or images")] = [],  # noqa: B006 - never changed, and the schema needs the default
        text: str = "",
        json_shape: Annotated[str, Field(description="example of JSON to reply with")] = "",
        max_words: Annotated[int, Field(ge=10, le=2000)] = 200,
    ) -> Report:
        """Have a free model read files, images or text, and answer a question with citations.

        Use it instead of reading a lot yourself. It is less capable than you: check the cited
        lines before acting on them.
        """
        return await reader.ask(
            _workspace(context), Question(question, json_shape, max_words), paths, text
        )
