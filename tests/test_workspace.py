"""Tests for finding the agent's project directory."""

from pathlib import Path

import pytest

from frugal_mcp.errors import InputError
from frugal_mcp.workspace import Workspace, find_workspace


def test_directory_sent_by_the_host_wins(tmp_path: Path) -> None:
    environ = {"FRUGAL_MCP_WORKSPACE": "/elsewhere"}
    found = find_workspace({"agent-working-dir": str(tmp_path)}, environ)
    assert found == Workspace(tmp_path)


def test_environment_variable_is_next(tmp_path: Path) -> None:
    assert find_workspace({}, {"FRUGAL_MCP_WORKSPACE": str(tmp_path)}) == Workspace(tmp_path)


def test_current_directory_is_last(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert find_workspace(None, {}) == Workspace(tmp_path)
    assert find_workspace(None, {"PLUGIN_ROOT": "/plugins/frugal"}) == Workspace(tmp_path)


def test_plugin_directory_is_not_a_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    found = find_workspace(None, {"PLUGIN_ROOT": str(tmp_path)})
    with pytest.raises(InputError, match="does not say which project is open"):
        found.resolve("src")
    assert found.resolve(str(tmp_path)) == tmp_path


def test_resolve_and_shorten(workspace: Workspace) -> None:
    path = workspace.resolve("app/web.py")
    assert path == workspace.root / "app" / "web.py"
    assert workspace.shorten(path) == "app/web.py"
    assert workspace.shorten(Path("/etc/hosts")) == "/etc/hosts"
    with pytest.raises(InputError, match="No such file or directory: nope"):
        workspace.resolve("nope")
