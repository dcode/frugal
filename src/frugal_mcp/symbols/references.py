"""Finds where symbols are used, and in which definition each use is."""

import asyncio
from collections.abc import Sequence
from itertools import groupby
from pathlib import Path

from tree_sitter import Parser

from frugal_mcp.ripgrep import Hit, search_files
from frugal_mcp.symbols.index import SymbolIndex, enclosing
from frugal_mcp.symbols.languages import language_of
from frugal_mcp.symbols.model import Symbol

# A line number, and the definition that contains it.
type Use = tuple[int, Symbol | None]
type References = dict[Path, list[Use]]


async def find_references(
    index: SymbolIndex, definitions: Sequence[Symbol], directory: Path
) -> References:
    """Find uses of some definitions.

    Uses are matched by name, the way the language spells a reference. Mentions in comments
    and strings are left out where a grammar is available to tell.

    Args:
        index: The symbol index, for naming the definition around each use.
        definitions: What to look for.
        directory: Where to look.

    Returns:
        For each file, the lines with a use and the definition that contains each.
    """
    queries = {
        query
        for symbol in definitions
        if (language := language_of(symbol.path))
        for query in language.references(symbol)
    }
    defined = {(symbol.path, symbol.line) for symbol in definitions}
    results = await asyncio.gather(*(search_files(query, directory) for query in queries))
    hits = sorted(
        {hit for result in results for hit in result.items if (hit.path, hit.line) not in defined},
        key=lambda hit: (hit.path, hit.line),
    )
    references: References = {}
    for path, group in groupby(hits, key=lambda hit: hit.path):
        used = await asyncio.to_thread(_uses, path, list(group))
        if used:
            symbols = await index.of_file(path)
            references[path] = [(line, enclosing(symbols, line)) for line in used]
    return references


def _uses(path: Path, hits: list[Hit]) -> list[int]:
    """Keep the hits that are code."""
    language = language_of(path)
    if language is None:
        return sorted({hit.line for hit in hits})
    if language.grammar is None:
        return sorted({hit.line for hit in hits if language.is_use(hit.text, hit.column)})
    root = Parser(language.grammar).parse(path.read_bytes()).root_node
    lines = set()
    for hit in hits:
        # Tree-sitter columns count bytes.
        point = (hit.line - 1, len(hit.text[: hit.column].encode()))
        node = root.named_descendant_for_point_range(point, point)
        if node and language.is_code(node):
            lines.add(hit.line)
    return sorted(lines)
