"""Tests for the symbol index and for finding symbols by name."""

import os
from pathlib import Path

import pytest

from frugal_mcp.symbols import index as module
from frugal_mcp.symbols.index import SymbolIndex, enclosing, find, suggest
from frugal_mcp.symbols.model import Symbol
from frugal_mcp.workspace import Workspace


@pytest.fixture
async def symbols(workspace: Workspace) -> list[Symbol]:
    """Every symbol of the sample project."""
    return await SymbolIndex().of_directory(workspace.root)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("home", ["Site.home"]),
        ("Site.home", ["Site.home"]),
        ("app.web.Site.home", ["Site.home"]),
        ("app.urls.build", ["build"]),
        ("SITE", ["Site"]),
        ("aws_instance.web[0].id", ["aws_instance.web"]),
        ("var.region", ["var.region"]),
        ("nginx : Install nginx", ["nginx : Install nginx"]),
        ("other : Install nginx", ["nginx : Install nginx"]),
        ("TASK [nginx : Install nginx] ******", ["nginx : Install nginx"]),
        ("RUNNING HANDLER [nginx : Restart nginx]", ["nginx : Restart nginx"]),
        ("nginx : nope", []),
        ("nope", []),
        ("app.nope", []),
    ],
)
def test_find(symbols: list[Symbol], name: str, expected: list[str]) -> None:
    assert [symbol.qualname for symbol in find(symbols, name)] == expected


def test_module_path_tells_namesakes_apart() -> None:
    def function(path: str) -> Symbol:
        return Symbol("function", "f", "f", Path(path), 1, 1)

    first, second = function("/p/pkg/a.py"), function("/p/pkg/b/__init__.py")
    assert find([first, second], "pkg.a.f") == [first]
    assert find([first, second], "pkg.b.f") == [second]
    assert find([first, second], "pkg.c.f") == [first, second]


def test_suggest_offers_names_that_contain_or_resemble(symbols: list[Symbol]) -> None:
    assert suggest(symbols, "app.hom") == ["Site.home"]
    assert suggest(symbols, "biuld") == ["build"]
    assert suggest(symbols, "zzzz.") == []


async def test_only_changed_files_are_read_again(tmp_path: Path) -> None:
    file = tmp_path / "a.py"
    file.write_text("def one(): ...\n", encoding="utf-8", newline="\n")
    os.utime(file, ns=(1, 1))
    index = SymbolIndex()
    first = await index.of_file(file)
    assert await index.of_file(file) is first
    file.write_text("def two(): ...\n", encoding="utf-8", newline="\n")
    assert [symbol.name for symbol in await index.of_file(file)] == ["two"]


async def test_files_that_cannot_be_indexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.py").write_text("def one(): ...\n", encoding="utf-8", newline="\n")
    (tmp_path / "a.txt").write_text("def one(): ...\n", encoding="utf-8", newline="\n")
    index = SymbolIndex()
    assert await index.of_file(tmp_path / "a.txt") == []
    assert await index.of_file(tmp_path / "gone.py") == []
    monkeypatch.setattr(module, "MAX_FILE_BYTES", 1)
    assert await index.of_file(tmp_path / "a.py") == []


async def test_enclosing_is_the_innermost(workspace: Workspace) -> None:
    symbols = await SymbolIndex().of_file(workspace.root / "app" / "web.py")
    assert getattr(enclosing(symbols, 12), "qualname", None) == "Site.home"
    assert getattr(enclosing(symbols, 5), "qualname", None) == "Site"
    assert enclosing(symbols, 1) is None
