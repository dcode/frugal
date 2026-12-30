"""Markdown headings, so that a long document can be outlined like source code."""

import re
from pathlib import Path

from frugal_mcp.files import decode, to_lines
from frugal_mcp.symbols.model import Symbol

_HEADING = re.compile(r"(#{1,6})\s+(.+?)\s*#*$")
_FENCE = re.compile(r"\s*(```|~~~)")


def extract(path: Path, source: bytes) -> list[Symbol]:
    """Find the headings in a Markdown file.

    Args:
        path: Absolute path of the file.
        source: Its content.

    Returns:
        One symbol per heading, reaching up to the next heading of the same or a higher level.
    """
    lines = to_lines(decode(source))
    headings: list[tuple[int, int, str]] = []
    in_fence = False
    for number, line in enumerate(lines, 1):
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and (match := _HEADING.match(line)):
            headings.append((number, len(match[1]), match[2]))
    return [
        Symbol(
            kind="heading",
            name=title,
            qualname=title,
            path=path,
            line=number,
            end=next((n - 1 for n, lvl, _ in headings if n > number and lvl <= level), len(lines)),
            depth=level - 1,
        )
        for number, level, title in headings
    ]
