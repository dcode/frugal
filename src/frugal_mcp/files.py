"""Reads text files the same way on every system.

Python's own text mode uses the system's encoding, which is not UTF-8 on Windows, and turns a
lone carriage return into a new line, which would make line numbers differ from ripgrep's.
"""

import codecs
import re
from pathlib import Path

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_UTF16 = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)


def is_binary(data: bytes) -> bool:
    """Tell whether a file is something other than text.

    Args:
        data: Its content.

    Returns:
        True if there is a NUL byte near the start, as ripgrep and git decide it. UTF-16 is
        text: Windows PowerShell writes it when output is redirected to a file.
    """
    return b"\0" in data[:8192] and not data.startswith(_UTF16)


def decode(data: bytes) -> str:
    """Decode text. Bytes that make no sense are replaced, never an error.

    Args:
        data: UTF-8, or UTF-16 with a byte order mark.

    Returns:
        The text, without a byte order mark.
    """
    encoding = "utf-16" if data.startswith(_UTF16) else "utf-8-sig"
    return data.decode(encoding, errors="replace")


def without_colors(text: str) -> str:
    """Remove the escape sequences that a terminal turns into colors and links.

    Args:
        text: Output of a command.

    Returns:
        The text that a person would see.
    """
    return _ANSI.sub("", text)


def to_lines(text: str) -> list[str]:
    r"""Split text into lines, numbered as ripgrep and editors do.

    ``str.splitlines`` also splits at form feeds and other characters.

    Args:
        text: Any text.

    Returns:
        The lines, without ``\n`` or ``\r\n``.
    """
    return [line.removesuffix("\r") for line in text.removesuffix("\n").split("\n")] if text else []


def read_lines(path: Path) -> list[str]:
    """Read the lines of a text file.

    Args:
        path: The file.

    Returns:
        Its lines, without line endings.
    """
    return to_lines(decode(path.read_bytes()))
