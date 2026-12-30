"""Tests for token estimates and output fitting."""

import pytest

from frugal_mcp.budget import clip, estimate_tokens, fit_lines, one_line


def test_estimate_rounds_up() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("a") == 1
    assert estimate_tokens("a" * 36) == 10


@pytest.mark.parametrize(
    ("focus", "expected"),
    [(0, "0123…"), (5, "…4567…"), (9, "…6789")],
)
def test_clip_keeps_the_focus_visible(focus: int, expected: str) -> None:
    assert clip("0123456789", 4, focus) == expected


def test_clip_leaves_short_text_alone() -> None:
    assert clip("abc", 4) == "abc"


def test_one_line() -> None:
    assert one_line("  a\n\tb  c ") == "a b c"


def test_fit_lines_reports_what_it_dropped() -> None:
    assert fit_lines(["aaa", "bbb", "ccc"], 4) == (["aaa", "bbb"], 1)
    assert fit_lines(["aaa"], 10) == (["aaa"], 0)


def test_fit_lines_always_keeps_one() -> None:
    assert fit_lines(["a" * 100, "b"], 1) == (["a" * 100], 1)
