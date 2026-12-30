"""Tests for the ripgrep adapter, against the real engine."""

import string
from pathlib import Path

import pytest

from frugal_mcp import ripgrep
from frugal_mcp.errors import InputError
from frugal_mcp.ripgrep import BadPatternError, Query, list_files, search_files


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A git repository with the kinds of files that need care."""
    root = tmp_path / "tree"
    files = {
        ".gitignore": "ignored.txt\n",
        "ignored.txt": "needle\n",
        ".github/ci.yml": "needle\n",
        ".venv/lib.py": "needle\n",
        "node_modules/x.js": "needle\n",
        "roles/a/tasks/main.yml": "needle\n",
        "b.txt": "one\ntwo needle\nthree\nfour\nfive needle\n",
    }
    (root / ".git").mkdir(parents=True)
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content, encoding="utf-8", newline="\n")
    (root / "binary").write_bytes(b"\0needle\0")
    return root


async def test_lists_files_that_matter(tree: Path) -> None:
    names = [path.relative_to(tree).as_posix() for path in await list_files(tree)]
    assert names == [".github/ci.yml", ".gitignore", "b.txt", "binary", "roles/a/tasks/main.yml"]
    assert await list_files(tree, ["*.txt"]) == [tree / "b.txt"]


async def test_search_is_ordered_and_skips_noise(tree: Path) -> None:
    hits = await search_files(Query("needle"), tree)
    found = [(hit.path.relative_to(tree).as_posix(), hit.line) for hit in hits.items]
    assert found == [
        (".github/ci.yml", 1),
        ("b.txt", 2),
        ("b.txt", 5),
        ("roles/a/tasks/main.yml", 1),
    ]
    assert hits.complete


@pytest.mark.parametrize(
    ("glob", "files"),
    [
        ("*.yml", 2),
        ("tasks/*.yml", 1),
        ("./tasks/*.yml", 1),
        ("**/tasks/*.yml", 1),
        ("!tasks/*.yml", 2),
        ("!*.yml", 1),
    ],
)
async def test_globs_match_at_any_depth(tree: Path, glob: str, files: int) -> None:
    hits = await search_files(Query("needle", glob=glob), tree)
    assert len({hit.path for hit in hits.items}) == files


async def test_context_lines_are_marked_and_not_repeated(tree: Path) -> None:
    hits = await search_files(Query("needle", context=2), tree / "b.txt")
    assert [(hit.line, hit.is_match) for hit in hits.items] == [
        (1, False),
        (2, True),
        (3, False),
        (4, False),
        (5, True),
    ]


async def test_literal_search_takes_every_character_as_is(tmp_path: Path) -> None:
    text = string.punctuation + " é→ " + string.ascii_letters
    (tmp_path / "a.txt").write_text(text + "\n", encoding="utf-8", newline="\n")
    hits = await search_files(Query(text, literal=True), tmp_path)
    assert [hit.text for hit in hits.items] == [text]


async def test_columns_count_characters(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("é→ Needle\n", encoding="utf-8", newline="\n")
    hits = await search_files(Query("needle", ignore_case=True), tmp_path)
    assert hits.items[0].column == 3


async def test_multiline_match_covers_each_line(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one\n  two\nthree\n", encoding="utf-8", newline="\n")
    hits = await search_files(Query(r"one\n\s+two"), tmp_path)
    assert [(hit.line, hit.text) for hit in hits.items] == [(1, "one"), (2, "  two")]


async def test_empty_match(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a\n\nb\n", encoding="utf-8", newline="\n")
    hits = await search_files(Query("^$"), tmp_path)
    assert [(hit.line, hit.text) for hit in hits.items] == [(2, "")]


async def test_bad_pattern_and_bad_glob_are_told_apart(tmp_path: Path) -> None:
    with pytest.raises(BadPatternError, match="unclosed group"):
        await search_files(Query("foo("), tmp_path)
    with pytest.raises(InputError, match="glob") as caught:
        await search_files(Query("foo", glob="{a"), tmp_path)
    assert not isinstance(caught.value, BadPatternError)


async def test_stops_at_the_limit(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ripgrep, "MAX_HITS", 2)
    hits = await search_files(Query("needle"), tree)
    assert len(hits.items) == 2
    assert not hits.complete
