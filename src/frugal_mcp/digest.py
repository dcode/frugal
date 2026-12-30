"""The digest tool: condenses a log to its errors, its summary and one of each kind of line.

Diffs are recognized and left to ``diff.py``.

There is no model involved. Every line shown is a real line of the log, with its number, so
the agent can read around it with the search tool.
"""

import asyncio
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from frugal_mcp.budget import HOST_OUTPUT_TOKENS, clip, estimate_tokens
from frugal_mcp.diff import condense_diff
from frugal_mcp.errors import InputError
from frugal_mcp.files import decode, without_colors
from frugal_mcp.report import Report
from frugal_mcp.workspace import Workspace

MAX_BYTES = 50_000_000
LINE_WIDTH = 300

_ERROR = re.compile(
    r"\b(?:errors?|fail(?:ed|ures?)?|fatal|exceptions?|traceback|panic|critical|denied|"
    r"unreachable|killed|no such file|timed out|segmentation fault|command not found)\b"
    r"|^E {3}|(?-i:\w(?:Error|Exception)\b)",
    re.IGNORECASE,
)
# "0 errors", "failed=0" and the like say that all is well.
_NO_ERROR = re.compile(
    r"\b(?:0|no|without)\s+(?:errors?|fail(?:ed|ures?))\b"
    r"|\b(?:failed|errors?|failures?|unreachable)\s*[=:]\s*0\b",
    re.IGNORECASE,
)
_WARNING = re.compile(r"\bwarn(?:ing)?s?\b|\bdeprecat", re.IGNORECASE)
_SUMMARY = re.compile(
    r"^(?:PLAY RECAP|Plan: \d|Apply complete|Destroy complete|No changes|Ran \d+ tests?)"
    r"|^=+ .*\b(?:passed|failed|errors?)\b.* =+$|\bok=\d+\s+changed=\d+"
)
# Headings that say which step the following lines belong to.
_HEADING = re.compile(r"^(?:TASK|PLAY|RUNNING HANDLER) \[|^=+ .+ =+$|^_{3,} .+ _{3,}$|^##\[group\]")

_TIME = re.compile(r"\d{4}-\d\d-\d\d[T ]?|\d\d:\d\d:\d\d(?:[.,]\d+)?Z?")
_VARIABLE = re.compile(r"0x[0-9a-f]+|\b[0-9a-f]{8,}(?:-[0-9a-f]{4,})*\b|\d+", re.IGNORECASE)


async def digest(workspace: Workspace, path: str, max_tokens: int) -> Report:
    """Condense a log file or a diff.

    Args:
        workspace: The agent's project directory.
        path: The file with the log or the diff.
        max_tokens: Budget for the output.

    Returns:
        The condensed text.

    Raises:
        InputError: The path is a directory, or the file is too large.
    """
    target = workspace.resolve(path)
    if target.is_dir():
        raise InputError(f"{path} is a directory; pass a log file.")
    if target.stat().st_size > MAX_BYTES:
        raise InputError(f"{path} is over {MAX_BYTES // 1_000_000} MB; use search on it instead.")
    text = decode(await asyncio.to_thread(target.read_bytes))
    body = await asyncio.to_thread(_digest, text, max_tokens)
    baseline = min(estimate_tokens(text), HOST_OUTPUT_TOKENS)
    return Report(f"{workspace.shorten(target)}: {body}", baseline)


def _digest(text: str, max_tokens: int) -> str:
    return condense_diff(text, max_tokens) or condense(text, max_tokens)


@dataclass(slots=True)
class _Repeats:
    """Lines that differ only in details; the first stands for all of them."""

    first: int
    last: int
    count: int = 1


@dataclass(slots=True)
class _Selection:
    """The lines chosen so far."""

    lines: list[str]
    groups: list[_Repeats]
    budget: int
    chosen: set[int] = field(default_factory=set)

    def add(self, indexes: Iterable[int]) -> None:
        """Choose lines while they fit, skipping blank ones and repeats of earlier lines."""
        for index in indexes:
            if index in self.chosen or not self.lines[index].strip(" \t│╷╵"):
                continue
            if self.groups[index].first != index:
                continue
            cost = estimate_tokens(self.render(index) + "\n")
            if cost > self.budget:
                return
            self.budget -= cost
            self.chosen.add(index)

    def render(self, index: int) -> str:
        group = self.groups[index]
        repeats = f"  [x{group.count}, last at {group.last + 1}]" if group.count > 1 else ""
        return f"{index + 1}: {clip(self.lines[index].rstrip(), LINE_WIDTH)}{repeats}"


def condense(text: str, max_tokens: int) -> str:
    """Pick the lines of a log that matter most.

    Args:
        text: The log.
        max_tokens: Budget for the lines.

    Returns:
        A line of totals, then the chosen lines in their original order.
    """
    lines = [_clean(line) for line in text.removesuffix("\n").split("\n")]
    errors = [index for index, line in enumerate(lines) if _is_error(line)]
    warnings = [i for i, line in enumerate(lines) if _WARNING.search(line) and not _is_error(line)]
    selection = _Selection(lines, _group(lines, set(errors)), max_tokens)
    # In order of importance: how it ended, what went wrong, then whatever else fits.
    selection.add(index for index, line in enumerate(lines) if _SUMMARY.search(line))
    selection.add(range(len(lines) - 1, max(-1, len(lines) - 6), -1))
    for index in errors:
        selection.add(_event(lines, index))
    selection.add(warnings)
    selection.add(range(len(lines)))
    totals = f"{len(lines)} lines, {len(errors)} with errors, {len(warnings)} with warnings"
    return "\n".join([totals, *(selection.render(index) for index in sorted(selection.chosen))])


def _clean(line: str) -> str:
    """Remove colors, and all but the final state of a progress bar."""
    states = [state for state in without_colors(line).split("\r") if state.strip()]
    return states[-1] if states else ""


def _is_error(line: str) -> bool:
    return bool(_ERROR.search(_NO_ERROR.sub("", line)))


def _group(lines: list[str], errors: set[int]) -> list[_Repeats]:
    """Group lines that say the same thing. Errors must match exactly, apart from the time."""
    groups: dict[str, _Repeats] = {}
    result = []
    for index, line in enumerate(lines):
        key = _TIME.sub("", line)
        if index not in errors:
            key = _VARIABLE.sub("#", key)
        group = groups.setdefault(key, _Repeats(index, index, 0))
        group.last = index
        group.count += 1
        result.append(group)
    return result


def _event(lines: list[str], index: int) -> Iterator[int]:
    """Yield an error line, the heading it is under and the details that follow it."""
    yield index
    above = range(index - 1, max(-1, index - 200), -1)
    yield from [i for i in above if _HEADING.search(lines[i])][:1]
    details = []
    for after in range(index + 1, len(lines)):
        if not lines[after].startswith((" ", "\t", "│", "|")):
            # The message of a Python traceback comes after its indented frames.
            if lines[index].startswith("Traceback"):
                details.append(after)
            break
        details.append(after)
    # The innermost frames of a long stack trace say the most.
    yield from details if len(details) <= 16 else details[:4] + details[-12:]
