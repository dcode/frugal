"""Tests for collecting and splitting what an assist model reads."""

import base64
from pathlib import Path

import pytest

from frugal_mcp.assist import documents
from frugal_mcp.assist.documents import Sources, collect, split
from frugal_mcp.budget import estimate_tokens
from frugal_mcp.errors import InputError
from frugal_mcp.workspace import Workspace


async def test_reads_files_directories_and_text(workspace: Workspace) -> None:
    sources = await collect(workspace, ["README.md", "app"], "pasted\ntext")
    assert list(sources.texts) == [
        "text",
        "README.md",
        "app/__init__.py",
        "app/urls.py",
        "app/web.py",
    ]
    assert sources.texts["text"] == ["pasted", "text"]
    assert sources.tokens > 100
    assert sources.notes == []


async def test_files_elsewhere_get_short_names(workspace: Workspace, tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    for name in ("README.md", "a.log", "text"):
        (logs / name).write_text("x\n", encoding="utf-8", newline="\n")
    one = await collect(workspace, [str(logs / "a.log")], "")
    assert list(one.texts) == ["a.log"]
    directory = await collect(workspace, [str(logs)], "")
    assert list(directory.texts) == ["logs/README.md", "logs/a.log", "logs/text"]
    # Two files, or a file and the pasted text, never share a name.
    paths = ["README.md", str(logs / "README.md"), str(logs / "text"), "README.md"]
    alike = await collect(workspace, paths, "pasted")
    assert list(alike.texts) == [
        "text",
        "README.md",
        (logs / "README.md").as_posix(),
        (logs / "text").as_posix(),
    ]


async def test_reads_pictures(workspace: Workspace) -> None:
    (workspace.root / "a.PNG").write_bytes(b"\0png")
    sources = await collect(workspace, ["a.PNG"], "")
    assert sources.images["a.PNG"].media_type == "image/png"
    assert base64.b64decode(sources.images["a.PNG"].base64) == b"\0png"
    assert sources.tokens == documents.IMAGE_TOKENS


async def test_directories_leave_out_what_cannot_be_sent(workspace: Workspace) -> None:
    many = workspace.root / "many"
    many.mkdir()
    (many / "ok.txt").write_text('password = "hunter22"\n', encoding="utf-8", newline="\n")
    for number in range(6):
        (many / f"{number}.bin").write_bytes(b"\0")
    sources = await collect(workspace, ["many"], "")
    assert sources.texts == {"many/ok.txt": ['password = "[redacted]"']}
    assert sources.notes == [
        "6 files not read (binary, large or secret): many/0.bin, many/1.bin, many/2.bin, "
        "many/3.bin, many/4.bin, …",
        "1 credentials were redacted before sending",
    ]


async def test_few_left_out_files_are_all_named(workspace: Workspace) -> None:
    (workspace.root / "app" / "x.bin").write_bytes(b"\0")
    sources = await collect(workspace, ["app"], "")
    assert sources.notes == ["1 files not read (binary, large or secret): app/x.bin"]


async def test_a_named_file_that_cannot_be_sent_is_an_error(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    (workspace.root / ".env").write_text("A=1\n", encoding="utf-8", newline="\n")
    (workspace.root / "x.bin").write_bytes(b"\0")
    with pytest.raises(InputError, match="says that it holds secrets"):
        await collect(workspace, [".env"], "")
    with pytest.raises(InputError, match="is a binary file"):
        await collect(workspace, ["x.bin"], "")
    monkeypatch.setattr(documents, "MAX_FILE_BYTES", 1)
    with pytest.raises(InputError, match="is over"):
        await collect(workspace, ["README.md"], "")


async def test_nothing_or_too_much(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(InputError, match="Nothing to read"):
        await collect(workspace, [], "")
    monkeypatch.setattr(documents, "MAX_FILES", 2)
    with pytest.raises(InputError, match="name a smaller directory"):
        await collect(workspace, ["app"], "")


def test_split_numbers_lines_and_keeps_small_files_together() -> None:
    sources = Sources(texts={"a": ["x", "y"], "b": ["z"]})
    assert split(sources, 1000) == ["=== a ===\n1: x\n2: y\n=== b ===\n1: z"]
    assert split(Sources(), 1000) == []


def test_split_continues_long_files_in_the_next_part() -> None:
    parts = split(Sources(texts={"a": ["x" * 30] * 20 + ["y" * 5000]}), 100)
    assert len(parts) > 2
    assert all(estimate_tokens(part) <= 110 for part in parts)
    assert parts[1].startswith("=== a === (continued)\n")
    assert parts[-1].endswith("y…")
    numbers = [line.split(":")[0] for part in parts for line in part.splitlines()[1:]]
    assert numbers == [str(number) for number in range(1, 22)]
