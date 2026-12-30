"""Collects what an assist model should read, and splits it to fit the model."""

import asyncio
import base64
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from frugal_mcp.assist.client import Image
from frugal_mcp.assist.secrets import holds_secrets, redact
from frugal_mcp.budget import estimate_tokens
from frugal_mcp.errors import InputError
from frugal_mcp.files import decode, is_binary, to_lines
from frugal_mcp.ripgrep import list_files
from frugal_mcp.workspace import Workspace

MAX_FILES = 300
MAX_FILE_BYTES = 10_000_000

# What a picture costs a model varies by vendor and size; this is a typical figure.
IMAGE_TOKENS = 1_000

_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


@dataclass(slots=True)
class Sources:
    """Everything there is to read.

    Attributes:
        texts: Lines of each text, by the name shown to the model.
        images: Pictures, by name.
        notes: What was left out, for the agent to know.
    """

    texts: dict[str, list[str]] = field(default_factory=dict)
    images: dict[str, Image] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def tokens(self) -> int:
        """Estimated tokens it would cost the agent to read all this itself."""
        text = sum(estimate_tokens("\n".join(lines)) for lines in self.texts.values())
        return text + IMAGE_TOKENS * len(self.images)


async def collect(workspace: Workspace, paths: Sequence[str], text: str) -> Sources:
    """Read files, directories and pasted text.

    Args:
        workspace: The agent's project directory.
        paths: Files and directories. Directories contribute their text files.
        text: Text passed directly.

    Returns:
        What was read, with credentials removed.

    Raises:
        InputError: There is nothing to read, or a named file cannot be sent.
    """
    sources = Sources()
    named_as = {"text": Path()} if text else {}
    if text:
        sources.texts["text"] = to_lines(text)
    skipped = []
    for path in paths:
        target = workspace.resolve(path)
        named = target.is_file()
        files = [target] if named else await list_files(target)
        if len(files) > MAX_FILES:
            raise InputError(f"{path} has {len(files)} files; name a smaller directory.")
        for file in files:
            name = _name(workspace, file, target)
            if named_as.setdefault(name, file) != file:
                name = file.as_posix()
            if problem := await asyncio.to_thread(_load, file, name, sources):
                if named:
                    raise InputError(f"{name} was not sent to the assist model: {problem}.")
                skipped.append(name)
    redacted = 0
    for name, lines in sources.texts.items():
        clean, count = redact("\n".join(lines))
        redacted += count
        sources.texts[name] = clean.split("\n")
    if skipped:
        shown = ", ".join(skipped[:5]) + (", …" if len(skipped) > 5 else "")
        sources.notes.append(f"{len(skipped)} files not read (binary, large or secret): {shown}")
    if redacted:
        sources.notes.append(f"{redacted} credentials were redacted before sending")
    if not sources.texts and not sources.images:
        raise InputError("Nothing to read: pass paths of text files or images, or text.")
    return sources


def _name(workspace: Workspace, file: Path, asked_for: Path) -> str:
    """Name a file as short as the agent will still recognize. Every citation repeats it."""
    if file.is_relative_to(workspace.root):
        return workspace.shorten(file)
    return file.relative_to(asked_for.parent).as_posix()


def _load(file: Path, name: str, sources: Sources) -> str | None:
    """Read one file. Returns the reason if it must be left out."""
    if holds_secrets(file):
        return "its name says that it holds secrets"
    if file.stat().st_size > MAX_FILE_BYTES:
        return f"it is over {MAX_FILE_BYTES // 1_000_000} MB"
    data = file.read_bytes()
    if media_type := _IMAGE_TYPES.get(file.suffix.lower()):
        sources.images[name] = Image(media_type, base64.b64encode(data).decode())
    elif is_binary(data):
        return "it is a binary file"
    else:
        sources.texts[name] = to_lines(decode(data))
    return None


def split(sources: Sources, max_tokens: int) -> list[str]:
    """Write the texts with line numbers, in parts that each fit a budget.

    Args:
        sources: What to read.
        max_tokens: Budget of each part.

    Returns:
        The parts, in order. Small files share one; a large file spans several.
    """
    parts: list[str] = []
    current: list[str] = []
    used = 0
    for name, lines in sources.texts.items():
        heading = f"=== {name} ==="
        current.append(heading)
        used += estimate_tokens(heading + "\n")
        for number, line in enumerate(lines, 1):
            row = f"{number}: {line}"
            cost = estimate_tokens(row + "\n")
            # A single line can be larger than the budget, for example in minified files.
            if cost > max_tokens:
                row = row[:max_tokens] + "…"
                cost = estimate_tokens(row)
            if used + cost > max_tokens:
                parts.append("\n".join(current))
                current = [f"{heading} (continued)"]
                used = estimate_tokens(current[0] + "\n")
            current.append(row)
            used += cost
    return [*parts, "\n".join(current)] if current else parts
