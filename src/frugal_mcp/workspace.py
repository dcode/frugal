"""Finds the directory that relative paths refer to, and turns paths into short ones."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frugal_mcp.errors import InputError

# Goose sends the session's directory with every tool call, so one server keeps up when the
# user changes directory in the middle of a session.
GOOSE_WORKING_DIR = "agent-working-dir"

WORKSPACE_ENV = "FRUGAL_MCP_WORKSPACE"


@dataclass(frozen=True, slots=True)
class Workspace:
    """The agent's project directory.

    Attributes:
        root: Absolute path of the directory.
        known: Whether the host said so. If not, only absolute paths can be used.
    """

    root: Path
    known: bool = True

    def resolve(self, path: str) -> Path:
        """Turn a path from the agent into an absolute path that exists.

        Args:
            path: Absolute, relative to the workspace, or starting with ``~``.

        Returns:
            The absolute path.

        Raises:
            InputError: Nothing exists there, or the path is relative and the workspace unknown.
        """
        expanded = Path(path).expanduser()
        if not self.known and not expanded.is_absolute():
            raise InputError(
                "This host does not say which project is open, so relative paths cannot be used. "
                f"Pass absolute paths, or set {WORKSPACE_ENV} to the project's directory in the "
                "host's settings for this server."
            )
        full = (self.root / expanded).resolve()
        if not full.exists():
            raise InputError(f"No such file or directory: {path} (workspace: {self.root})")
        return full

    def shorten(self, path: Path) -> str:
        """Give the shortest unambiguous spelling of a path.

        Args:
            path: An absolute path.

        Returns:
            The path relative to the workspace when it is inside it, else the absolute path.
        """
        # Forward slashes work everywhere, and backslashes would be doubled in JSON.
        shown = path.relative_to(self.root) if path.is_relative_to(self.root) else path
        return shown.as_posix()


def find_workspace(
    meta: Mapping[str, Any] | None, environ: Mapping[str, str] = os.environ
) -> Workspace:
    """Work out which directory the agent is working in.

    Args:
        meta: The ``_meta`` object of the tool call, if any.
        environ: The process environment.

    Returns:
        The workspace: what the host sent with the call, else ``FRUGAL_MCP_WORKSPACE``, else
        the directory the server was started in. Agent Plugins hosts start servers in the
        plugin's own directory; searching that by mistake would give confusing answers, so it
        is marked as not known.
    """
    if stated := (meta or {}).get(GOOSE_WORKING_DIR) or environ.get(WORKSPACE_ENV):
        return Workspace(Path(str(stated)).resolve())
    current = Path.cwd().resolve()
    plugin_root = environ.get("PLUGIN_ROOT")
    return Workspace(current, known=not plugin_root or current != Path(plugin_root).resolve())
