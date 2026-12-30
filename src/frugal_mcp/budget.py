"""Token estimates and the helpers that keep tool output inside a budget."""

import math
import re

# Measured with the o200k_base tokenizer on Python, HCL, YAML, Markdown and `rg` output
# (see docs/DESIGN.md, "Token estimates"). Real values run from 3.6 to 4.5, so this overstates.
CHARS_PER_TOKEN = 3.6

# Hosts cut long command output themselves (Goose at 50 KB). That, and not the size of a file
# or a log, is the most that a tool can claim to have saved in place of one command.
HOST_OUTPUT_TOKENS = round(50_000 / CHARS_PER_TOKEN)

_SPACES = re.compile(r"\s+")


def estimate_tokens(text: str) -> int:
    """Estimate how many tokens a model spends reading some text.

    An estimate is enough here: it sizes budgets and compares outputs with each
    other. A real tokenizer would add a large dependency and still be wrong for
    every other vendor's models.

    Args:
        text: The text to size.

    Returns:
        The estimated number of tokens.
    """
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def clip(text: str, width: int, focus: int = 0) -> str:
    """Shorten one line, keeping the part around a position.

    Args:
        text: The line to shorten.
        width: Longest result, not counting the ellipses.
        focus: Index in ``text`` that must stay visible.

    Returns:
        The line, with ``…`` where text was cut.
    """
    if len(text) <= width:
        return text
    # Leave a quarter of the window before the focus, for a little leading context.
    start = max(0, min(focus - width // 4, len(text) - width))
    end = start + width
    return f"{'…' if start else ''}{text[start:end]}{'…' if end < len(text) else ''}"


def one_line(text: str) -> str:
    """Collapse all whitespace so that a multi-line construct fits on one line.

    Args:
        text: Any text.

    Returns:
        The text on one line, with single spaces.
    """
    return _SPACES.sub(" ", text).strip()


def fit_lines(lines: list[str], max_tokens: int) -> tuple[list[str], int]:
    """Keep the leading lines that fit in a budget.

    Args:
        lines: Lines in the order they matter.
        max_tokens: The budget.

    Returns:
        The lines that fit (always at least one, if there are any) and how many were dropped.
    """
    used = 0
    for index, line in enumerate(lines):
        used += estimate_tokens(line + "\n")
        if used > max_tokens and index:
            return lines[:index], len(lines) - index
    return lines, 0
