"""The search tool: ripgrep results, rendered to fit a token budget."""

import textwrap
from dataclasses import replace
from itertools import groupby

from frugal_mcp.budget import HOST_OUTPUT_TOKENS, clip, estimate_tokens, fit_lines
from frugal_mcp.report import Report
from frugal_mcp.ripgrep import MAX_HITS, BadPatternError, Hit, Hits, Query, search_files
from frugal_mcp.workspace import Workspace

LINE_WIDTH = 200

# Tried in order until the result fits: how many matches to show per file, and whether to
# show context lines. Seeing something from every file beats seeing all of the first one.
_ATTEMPTS: tuple[tuple[int, bool], ...] = (
    (MAX_HITS, True),
    (MAX_HITS, False),
    (10, False),
    (5, False),
    (3, False),
    (1, False),
)

type Files = dict[str, list[Hit]]


async def search(
    workspace: Workspace,
    query: Query,
    path: str,
    *,
    files_only: bool,
    max_tokens: int,
) -> Report:
    """Search files and render the result.

    Two mistakes that would cost the agent another turn are corrected on the spot: a pattern
    that is not a valid regular expression is searched as plain text, and a search without
    results is repeated ignoring case. The output says so when that happens.

    Args:
        workspace: The agent's project directory.
        query: What to search for.
        path: File or directory to search.
        files_only: List files and counts instead of lines.
        max_tokens: Budget for the output.

    Returns:
        The rendered result.
    """
    target = workspace.resolve(path)
    note = ""
    try:
        hits = await search_files(query, target)
    except BadPatternError:
        query = replace(query, literal=True)
        hits = await search_files(query, target)
        note = "Not a valid regex; searched as plain text.\n"
    if not hits.items and not query.ignore_case:
        hits = await search_files(replace(query, ignore_case=True), target)
        note += "No matches with this case; these ignore case.\n" if hits.items else ""
    if not hits.items:
        where = f" in files matching {query.glob}" if query.glob else ""
        return Report(f"{note}No matches in {path}{where}.", baseline=0)
    files = {
        workspace.shorten(file): list(group)
        for file, group in groupby(hits.items, key=lambda hit: hit.path)
    }
    body = _file_list(files, max_tokens) if files_only else _matches(files, max_tokens)
    return Report(note + _total(files, hits) + body, baseline=_raw_size(files))


def _raw_size(files: Files) -> int:
    """Estimate what plain ``rg --line-number`` would have printed."""
    size = sum(
        estimate_tokens(f"{path}:{hit.line}:{hit.text}\n")
        for path, hits in files.items()
        for hit in hits
    )
    return min(size, HOST_OUTPUT_TOKENS)


def _count(hits: list[Hit]) -> int:
    return sum(hit.is_match for hit in hits)


def _total(files: Files, hits: Hits) -> str:
    count = f"{_count(hits.items)}{'' if hits.complete else '+'}"
    return f"{count} matches in {len(files)} files\n" if len(files) > 1 else ""


def _file_list(files: Files, max_tokens: int) -> str:
    """List files with match counts, most matches first."""
    ranked = sorted(files.items(), key=lambda item: (-_count(item[1]), item[0]))
    lines, dropped = fit_lines([f"{path} ({_count(hits)})" for path, hits in ranked], max_tokens)
    if dropped:
        lines.append(f"[{dropped} more files; narrow with path or glob]")
    return "\n".join(lines)


def _matches(files: Files, max_tokens: int) -> str:
    """Show matching lines, thinned out until they fit."""
    for limit, with_context in _ATTEMPTS:
        text = "\n".join(
            _file_block(path, hits, limit, with_context=with_context)
            for path, hits in files.items()
        )
        if estimate_tokens(text) <= max_tokens:
            if limit == MAX_HITS:
                return text
            return f"{text}\n[at most {limit} per file shown; narrow with path or glob for all]"
    return f"Too many to show lines, so files only:\n{_file_list(files, max_tokens)}"


def _file_block(path: str, hits: list[Hit], limit: int, *, with_context: bool) -> str:
    """Render the hits of one file under a single heading, so its path is paid for once."""
    if with_context and any(not hit.is_match for hit in hits):
        dedented = textwrap.dedent("\n".join(hit.text for hit in hits)).split("\n")
        shown = [
            f"{hit.line}{':' if hit.is_match else '-'} {clip(text, LINE_WIDTH)}"
            for hit, text in zip(hits, dedented, strict=True)
        ]
        return "\n".join([path, *shown])
    matches = [hit for hit in hits if hit.is_match]
    shown = [f"{hit.line}: {_trimmed(hit)}" for hit in matches[:limit]]
    if len(matches) > limit:
        shown.append(f"… {len(matches) - limit} more")
    return "\n".join([path, *shown])


def _trimmed(hit: Hit) -> str:
    """Drop the indentation, which says little about a line shown on its own."""
    indent = len(hit.text) - len(hit.text.lstrip())
    return clip(hit.text.strip(), LINE_WIDTH, focus=max(0, hit.column - indent))
