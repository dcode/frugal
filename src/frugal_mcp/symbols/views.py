"""The symbol and outline tools: renders symbols to fit a token budget."""

from collections import Counter
from collections.abc import Sequence
from itertools import groupby
from pathlib import Path
from typing import Literal

from frugal_mcp.budget import CHARS_PER_TOKEN, HOST_OUTPUT_TOKENS, clip, estimate_tokens, fit_lines
from frugal_mcp.errors import InputError
from frugal_mcp.files import read_lines
from frugal_mcp.report import Report
from frugal_mcp.symbols.index import SymbolIndex, find, suggest
from frugal_mcp.symbols.languages import LANGUAGES, language_of
from frugal_mcp.symbols.model import Symbol
from frugal_mcp.symbols.references import References, Use, find_references
from frugal_mcp.workspace import Workspace

type Want = Literal["refs", "body"]

SIGNATURE_WIDTH = 160

_SUPPORTED = ", ".join(suffix for language in LANGUAGES for suffix in language.suffixes)


async def lookup(
    index: SymbolIndex, workspace: Workspace, name: str, path: str, want: Want, max_tokens: int
) -> Report:
    """Show where a symbol is defined, with its uses or its source.

    Args:
        index: The symbol index.
        workspace: The agent's project directory.
        name: The symbol to look up.
        path: Directory or file to look in.
        want: ``refs`` for its uses, ``body`` for its source text.
        max_tokens: Budget for the output.

    Returns:
        The rendered result.
    """
    target = workspace.resolve(path)
    symbols = await (index.of_directory(target) if target.is_dir() else index.of_file(target))
    definitions = find(symbols, name)
    if not definitions:
        close = suggest(symbols, name)
        hint = f"Similar names: {', '.join(close)}" if close else "Try the search tool."
        return Report(f"No definition of {name} in {len(symbols)} symbols. {hint}", baseline=0)
    if want == "body":
        return _bodies(definitions, workspace, max_tokens)
    # Uses are looked for in the whole project, wherever the definition was found.
    directory = target if target.is_dir() else workspace.root
    references = await find_references(index, definitions, directory)
    lines, dropped = fit_lines([_headline(s, workspace) for s in definitions], max_tokens // 2)
    if dropped:
        lines.append(f"[{dropped} more definitions; use a qualified name or a path]")
    used = estimate_tokens("\n".join(lines))
    lines += _reference_lines(references, workspace, max_tokens - used)
    return Report("\n".join(lines), baseline=_grep_size(references, definitions))


def _headline(symbol: Symbol, workspace: Workspace) -> str:
    where = f"{workspace.shorten(symbol.path)}:{symbol.line}-{symbol.end}"
    signature = clip(symbol.signature, SIGNATURE_WIDTH)
    return f"{_title(symbol)}  {where}" + (f"\n  {signature}" if signature else "")


def _title(symbol: Symbol) -> str:
    """Say what a symbol is, unless its name already does, as in ``var.region``."""
    if symbol.qualname.startswith((f"{symbol.kind}.", "var.")):
        return symbol.qualname
    return f"{symbol.kind} {symbol.qualname}"


def _reference_lines(references: References, workspace: Workspace, budget: int) -> list[str]:
    """List uses per file, with less detail for each when there are too many."""
    if not references:
        return ["no references found"]
    total = sum(map(len, references.values()))
    ranked = sorted(references.items(), key=lambda item: (-len(item[1]), item[0]))
    rows: list[str] = []
    dropped = 0
    for describe in (_users, _line_numbers, _count):
        rows = [f"{workspace.shorten(path)}: {describe(uses)}" for path, uses in ranked]
        rows, dropped = fit_lines(rows, budget)
        if not dropped:
            break
    if dropped:
        rows.append(f"[{dropped} more files; narrow with path]")
    return [f"{total} references in {len(references)} files, matched by name:", *rows]


def _users(uses: list[Use]) -> str:
    """Write ``f 12,15; g 40`` so that each enclosing definition is named once."""
    return "; ".join(
        f"{user.qualname if user else 'top level'} {_line_numbers(list(group))}"
        for user, group in groupby(uses, key=lambda use: use[1])
    )


def _line_numbers(uses: list[Use]) -> str:
    return ",".join(str(line) for line, _ in uses)


def _count(uses: list[Use]) -> str:
    return f"{len(uses)}x"


def _grep_size(references: References, definitions: Sequence[Symbol]) -> int:
    """Estimate what grepping for the name would have printed: a line for each use."""
    found = [(path, len(uses)) for path, uses in references.items()]
    found += [(symbol.path, 1) for symbol in definitions]
    # A typical matching line is 50 characters, after the path and the line number.
    size = sum((len(path.name) + 80) * count for path, count in found)
    return min(round(size / CHARS_PER_TOKEN), HOST_OUTPUT_TOKENS)


def _bodies(definitions: list[Symbol], workspace: Workspace, max_tokens: int) -> Report:
    """Quote the source exactly, so that it can be used as the text to replace in an edit."""
    parts: list[str] = []
    left = max_tokens
    files = {symbol.path for symbol in definitions}
    sources = {path: read_lines(path) for path in files}
    for position, symbol in enumerate(definitions):
        if left <= 0:
            parts.append(f"[{len(definitions) - position} more definitions; use a qualified name]")
            break
        where = workspace.shorten(symbol.path)
        lines = sources[symbol.path][symbol.first - 1 : symbol.end]
        kept, dropped = fit_lines(lines, left)
        parts.append(f"{_title(symbol)}  {where}:{symbol.first}-{symbol.end}")
        parts += kept
        if dropped:
            parts.append(f"[{dropped} more lines, from {symbol.first + len(kept)}]")
        left -= estimate_tokens("\n".join(kept))
    baseline = sum(
        min(estimate_tokens("\n".join(lines)), HOST_OUTPUT_TOKENS) for lines in sources.values()
    )
    return Report("\n".join(parts), baseline)


async def outline(index: SymbolIndex, workspace: Workspace, path: str, max_tokens: int) -> Report:
    """Show the structure of a file, or what each file in a directory defines.

    Args:
        index: The symbol index.
        workspace: The agent's project directory.
        path: File or directory.
        max_tokens: Budget for the output.

    Returns:
        The rendered outline.

    Raises:
        InputError: The file's type is not supported.
    """
    target = workspace.resolve(path)
    if target.is_dir():
        return _directory_outline(await index.of_directory(target), target, max_tokens)
    if language_of(target) is None:
        raise InputError(
            f"No outline for {target.suffix or 'this kind of file'}; supported: {_SUPPORTED}."
        )
    lines = read_lines(target)
    symbols = [s for s in await index.of_file(target) if s.kind != "role"]
    # Leave out the most deeply nested symbols until the rest fits.
    deepest = max((s.depth for s in symbols), default=0)
    rows = [_outline_row(s) for s in symbols]
    while deepest and estimate_tokens("\n".join(rows)) > max_tokens:
        deepest -= 1
        rows = [_outline_row(s) for s in symbols if s.depth <= deepest]
    rows, _ = fit_lines(rows, max_tokens)
    hidden = len(symbols) - len(rows)
    heading = f"{workspace.shorten(target)}, {len(lines)} lines"
    notes = [f"[{hidden} more, nested deeper or further down]"] if hidden else []
    return Report(
        "\n".join([heading, *rows, *notes]),
        baseline=min(estimate_tokens("\n".join(lines)), HOST_OUTPUT_TOKENS),
    )


def _outline_row(symbol: Symbol) -> str:
    # Python signatures already contain the name; other languages need it spelled out.
    shows_name = symbol.name in symbol.signature and symbol.path.suffix in (".py", ".pyi")
    label = symbol.signature if shows_name else _title(symbol)
    if symbol.signature and not shows_name:
        label += f" ({symbol.signature})"
    return f"{'  ' * symbol.depth}{symbol.first}-{symbol.end} {clip(label, SIGNATURE_WIDTH)}"


def _directory_outline(symbols: list[Symbol], directory: Path, max_tokens: int) -> Report:
    rows = []
    size = 0
    for path, group in groupby(symbols, key=lambda symbol: symbol.path):
        size += min(round(path.stat().st_size / CHARS_PER_TOKEN), HOST_OUTPUT_TOKENS)
        top = [symbol for symbol in group if symbol.depth == 0 and symbol.kind != "role"]
        names = clip(", ".join(dict.fromkeys(symbol.qualname for symbol in top)), SIGNATURE_WIDTH)
        rows.append(f"{path.relative_to(directory).as_posix()}: {names}")
    kinds = Counter(symbol.kind for symbol in symbols)
    if not rows:
        return Report(f"Nothing to outline; supported: {_SUPPORTED}.", baseline=0)
    rows, dropped = fit_lines(rows, max_tokens)
    if dropped:
        rows.append(f"[{dropped} more files; outline a subdirectory]")
    counts = ", ".join(f"{count} {kind}" for kind, count in kinds.most_common())
    return Report("\n".join([counts, *rows]), baseline=size)
