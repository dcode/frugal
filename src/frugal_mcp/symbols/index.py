"""Keeps the symbols of a project in memory, and re-reads only the files that changed."""

import asyncio
import difflib
import re
from collections.abc import Iterator, Sequence
from pathlib import Path

from frugal_mcp.ripgrep import list_files
from frugal_mcp.symbols.languages import INDEXED_GLOBS, language_of
from frugal_mcp.symbols.model import Symbol

# Larger files are generated or data; parsing them costs more than it helps.
MAX_FILE_BYTES = 1_000_000

type _Stamp = tuple[int, int]

# How Ansible announces a task in its output, which is where task names get copied from.
_TASK_BANNER = re.compile(r"^(?:TASK|RUNNING HANDLER|PLAY)\s*\[(.*?)\]\s*\**\s*$")


class SymbolIndex:
    """Definitions per file, cached by modification time and size."""

    def __init__(self) -> None:
        """Create an empty index."""
        self._files: dict[Path, tuple[_Stamp, list[Symbol]]] = {}

    async def of_directory(self, directory: Path) -> list[Symbol]:
        """List every symbol below a directory.

        Args:
            directory: An absolute path.

        Returns:
            Symbols ordered by path, then as they appear in the file.
        """
        files = await list_files(directory, INDEXED_GLOBS)
        return await asyncio.to_thread(
            lambda: [symbol for file in files for symbol in self._read(file)]
        )

    async def of_file(self, path: Path) -> list[Symbol]:
        """List the symbols of one file.

        Args:
            path: An absolute path.

        Returns:
            Symbols as they appear in the file; none if the file type is not supported.
        """
        return await asyncio.to_thread(self._read, path)

    def _read(self, path: Path) -> list[Symbol]:
        language = language_of(path)
        try:
            status = path.stat()
            if language is None or status.st_size > MAX_FILE_BYTES:
                return []
            stamp = (status.st_mtime_ns, status.st_size)
            cached = self._files.get(path)
            if cached and cached[0] == stamp:
                return cached[1]
            symbols = language.extract(path, path.read_bytes())
        except OSError:  # Deleted since it was listed, or not readable.
            return []
        self._files[path] = (stamp, symbols)
        return symbols


def find(symbols: Sequence[Symbol], name: str) -> list[Symbol]:
    """Find definitions by name.

    Args:
        symbols: Where to look.
        name: A short name or a qualified one. Extra parts are tolerated at either end, so an
            import path, a Terraform resource address or an Ansible ``TASK [...]`` line work.

    Returns:
        The definitions that match the most specific reading of the name.
    """
    for candidate, module in _readings(name):
        if found := [s for s in symbols if candidate in (s.name, s.qualname)]:
            return [s for s in found if module and _is_module(s.path, module)] or found
    folded = name.casefold()
    return [s for s in symbols if folded in (s.name.casefold(), s.qualname.casefold())]


def suggest(symbols: Sequence[Symbol], name: str, limit: int = 8) -> list[str]:
    """Suggest names close to one that was not found.

    Args:
        symbols: Where to look.
        name: The name that was not found.
        limit: Most suggestions to return.

    Returns:
        Qualified names: those that contain the name first, then similar spellings.
    """
    names = {symbol.qualname: symbol for symbol in symbols}
    short = re.split(r"[.\s]", name)[-1].casefold()
    containing = sorted((n for n in names if short and short in n.casefold()), key=len)
    by_short_name = {symbol.name: qualname for qualname, symbol in names.items()}
    similar = [by_short_name[n] for n in difflib.get_close_matches(name, by_short_name, limit)]
    return list(dict.fromkeys(containing + similar))[:limit]


def enclosing(symbols: Sequence[Symbol], line: int) -> Symbol | None:
    """Find the innermost definition with a body that contains a line.

    Args:
        symbols: The symbols of one file.
        line: Line number, from 1.

    Returns:
        The symbol, or None at the top level of the file.
    """
    containing = [
        s
        for s in symbols
        if s.first <= line <= s.end and s.kind not in ("variable", "attribute", "var", "role")
    ]
    return min(containing, key=lambda s: s.end - s.first, default=None)


def _is_module(path: Path, module: tuple[str, ...]) -> bool:
    """Tell whether a file is the one that dotted module names lead to."""
    parts = path.parent.parts if path.stem == "__init__" else path.with_suffix("").parts
    return parts[-len(module) :] == module


def _readings(name: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Yield the ways to read a name, most specific first.

    Each comes with the leading parts that were left off, which may name a module.
    """
    if banner := _TASK_BANNER.match(name):
        name = banner[1]
    elif " " not in name:
        name = re.sub(r"\[[^\]]*\]", "", name)
    name = name.strip()
    yield name, ()
    if " : " in name:
        yield name.split(" : ", 1)[1], ()
        return
    parts = tuple(re.split(r"\.|::|/", name))
    # Trailing parts first: aws_instance.web.id is about aws_instance.web. Never fewer than
    # two parts, or flask.app.Flask would find anything that is called "flask".
    for count in range(len(parts) - 1, 1, -1):
        yield ".".join(parts[:count]), ()
    for skipped in range(1, len(parts)):
        yield ".".join(parts[skipped:]), parts[:skipped]
