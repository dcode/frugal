"""Tests for reading text the same way on every system."""

from pathlib import Path

import pytest

from frugal_mcp.files import decode, is_binary, read_lines, to_lines


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_encodings_that_editors_and_powershell_write(encoding: str) -> None:
    data = "é→\n".encode(encoding)
    assert decode(data) == "é→\n"
    assert not is_binary(data)


def test_other_bytes_are_replaced() -> None:
    assert decode(b"caf\xe9") == "caf\N{REPLACEMENT CHARACTER}"
    assert is_binary(b"a\0b")


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("", []),
        ("a", ["a"]),
        ("a\r\nb\n", ["a", "b"]),
        ("a\n\n", ["a", ""]),
        ("1%\r2%\nform\x0cfeed\n", ["1%\r2%", "form\x0cfeed"]),
    ],
)
def test_lines_are_numbered_as_ripgrep_does(text: str, lines: list[str]) -> None:
    assert to_lines(text) == lines


def test_read_lines(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"one\r\ntwo\r\n")
    assert read_lines(tmp_path / "a.txt") == ["one", "two"]
