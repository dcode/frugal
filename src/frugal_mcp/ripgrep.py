"""Searches files with ripgrep's own engine, inside this process.

``ripgrep-rs`` compiles ripgrep's Rust crates into a Python extension. Nothing here starts
another program, so searching works on machines where only approved executables may run
(docs/DESIGN.md, "Ripgrep").
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

import ripgrep_rs

from frugal_mcp.errors import InputError
from frugal_mcp.files import read_lines, to_lines

# A search that matches more than this is a mistake; stop reading rather than fill memory.
MAX_HITS = 20_000

# Hidden files are searched because CI and lint settings live there. These are the hidden or
# vendored trees nobody means to search; name one as the path to search inside it.
EXCLUDED = (".git", ".terraform", ".venv", "node_modules", "__pycache__")


class BadPatternError(InputError):
    """The pattern is not a valid regular expression."""


@dataclass(frozen=True, slots=True)
class Hit:
    """One line of a search result.

    Attributes:
        path: Absolute path of the file.
        line: Line number, from 1.
        text: The line, without its line ending.
        column: Index in ``text`` where the first match starts.
        is_match: False for a context line.
    """

    path: Path
    line: int
    text: str
    column: int = 0
    is_match: bool = True


@dataclass(frozen=True, slots=True)
class Query:
    """What to search for.

    Attributes:
        pattern: A regular expression, or plain text if ``literal``.
        glob: Only search files that match this glob, at any depth.
        ignore_case: Ignore case.
        literal: Treat the pattern as plain text.
        context: Lines to include before and after each match.
    """

    pattern: str
    glob: str | None = None
    ignore_case: bool = False
    literal: bool = False
    context: int = 0


@dataclass(frozen=True, slots=True)
class Hits:
    """The result of a search.

    Attributes:
        items: Matching and context lines, ordered by path and line.
        complete: False if the search was stopped at ``MAX_HITS``.
    """

    items: list[Hit]
    complete: bool = True


async def list_files(directory: Path, globs: Sequence[str] = ()) -> list[Path]:
    """List the files a search would look at.

    Args:
        directory: Where to look. ``.gitignore`` rules are respected in git repositories.
        globs: Only list files that match one of these.

    Returns:
        Absolute paths, sorted.
    """
    return sorted(Path(name) for name in await asyncio.to_thread(_walk, directory, globs))


async def search_files(query: Query, target: Path) -> Hits:
    """Search a file or directory.

    Args:
        query: What to search for.
        target: An absolute path.

    Returns:
        The lines found.

    Raises:
        BadPatternError: The pattern is not a valid regular expression.
        InputError: The glob is not valid.
    """
    return await asyncio.to_thread(_search, query, target)


def _walk(target: Path, globs: Sequence[str]) -> set[str]:
    def walk(globs: list[str] | None) -> set[str]:
        return set(
            ripgrep_rs.files([str(target)], globs=globs, glob_not=list(EXCLUDED), hidden=True)
        )

    # In ripgrep a glob overrides .gitignore: `-g '*.py'` also finds an ignored
    # local_settings.py. Agents do not expect that, so only keep what a plain walk finds.
    return walk([_anywhere(glob) for glob in globs]) & walk(None) if globs else walk(None)


def _search(query: Query, target: Path) -> Hits:
    pattern = _escape(query.pattern) if query.literal else query.pattern
    try:
        found = ripgrep_rs.search_structured(
            [pattern],
            [str(target)],
            globs=[_anywhere(query.glob)] if query.glob else None,
            glob_not=list(EXCLUDED),
            hidden=True,
            case_sensitive=not query.ignore_case,
            multiline=r"\n" in pattern,
            max_total=MAX_HITS,
        )
    except ValueError as exc:
        kind = BadPatternError if "regex" in str(exc) else InputError
        raise kind(str(exc)) from exc
    complete = len(found) < MAX_HITS
    if query.glob:
        allowed = _walk(target, ())  # See the comment there.
        found = [match for match in found if match.path in allowed]
    # Files are searched in parallel and come back in whatever order they finish.
    found.sort(key=lambda match: (match.path, match.line_number))
    items = [
        hit
        for name, matches in groupby(found, key=lambda match: match.path)
        for hit in _with_context(Path(name), list(matches), query.context)
    ]
    return Hits(items, complete)


def _with_context(path: Path, matches: list[ripgrep_rs.SearchMatch], context: int) -> list[Hit]:
    """Turn the matches of one file into hits, one per line, and add the lines around them."""
    hits: dict[int, Hit] = {}
    for match in matches:
        # Offsets count bytes; the column must count characters.
        before = match.line_text.encode()[: match.submatches[0].start]
        column = len(before.decode(errors="ignore"))
        for index, text in enumerate(to_lines(match.line_text) or [""]):
            line = match.line_number + index
            hits.setdefault(line, Hit(path, line, text, 0 if index else column))
    if context:
        lines = read_lines(path)
        for number in list(hits):
            for line in range(max(1, number - context), min(len(lines), number + context) + 1):
                hits.setdefault(line, Hit(path, line, lines[line - 1], is_match=False))
    return [hits[line] for line in sorted(hits)]


def _anywhere(glob: str) -> str:
    """Let a glob with a directory in it match at any depth, as one without already does.

    ripgrep would anchor ``tasks/*.yml`` to the server's own working directory, which the
    agent does not know.
    """
    negation, body = ("!", glob[1:]) if glob.startswith("!") else ("", glob)
    if "/" in body and not body.startswith(("/", "**/")):
        return f"{negation}**/{body.removeprefix('./')}"
    return glob


def _escape(text: str) -> str:
    """Escape plain text for Rust's regex syntax, which rejects some of ``re.escape``'s output."""
    return "".join(f"\\{char}" if char in r"\.+*?()|[]{}^$#&-~" else char for char in text)
