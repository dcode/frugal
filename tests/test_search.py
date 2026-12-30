"""Tests for how search results are rendered."""

from pathlib import Path

import pytest

from frugal_mcp import ripgrep
from frugal_mcp.report import Report
from frugal_mcp.ripgrep import Query
from frugal_mcp.search import search
from frugal_mcp.workspace import Workspace


async def run(
    workspace: Workspace, query: Query, *, files_only: bool = False, max_tokens: int = 1500
) -> Report:
    return await search(workspace, query, ".", files_only=files_only, max_tokens=max_tokens)


async def test_groups_matches_by_file(workspace: Workspace) -> None:
    report = await run(workspace, Query(r"build\(", glob="*.py"))
    assert report.text == (
        "3 matches in 2 files\n"
        "app/urls.py\n1: def build(name: str) -> str:\n"
        'app/web.py\n12: return build("home")\n18: return [build(n) for n in names]'
    )
    assert report.baseline > 0


async def test_shows_context_with_relative_indentation(workspace: Workspace) -> None:
    report = await run(workspace, Query(r"return build\(", context=1))
    assert report.text == (
        'app/web.py\n11- # build is only mentioned here\n12: return build("home")\n13- '
    )


async def test_invalid_regex_is_searched_as_text(workspace: Workspace) -> None:
    report = await run(workspace, Query("build(name"))
    assert report.text.startswith("Not a valid regex; searched as plain text.\napp/urls.py\n1:")


async def test_retries_ignoring_case(workspace: Workspace) -> None:
    report = await run(workspace, Query("CLASS site"))
    assert report.text == (
        "No matches with this case; these ignore case.\napp/web.py\n4: class Site:"
    )


@pytest.mark.parametrize("ignore_case", [True, False])
async def test_says_where_nothing_was_found(workspace: Workspace, ignore_case: bool) -> None:
    report = await run(workspace, Query("zebra", glob="*.py", ignore_case=ignore_case))
    assert report.text == "No matches in . in files matching *.py."
    assert (await run(workspace, Query("zebra"))).text == "No matches in .."


async def test_files_only(workspace: Workspace) -> None:
    report = await run(workspace, Query("build", glob="*.py"), files_only=True)
    assert report.text == "7 matches in 2 files\napp/web.py (6)\napp/urls.py (1)"


@pytest.fixture
def busy(tmp_path: Path) -> Workspace:
    """Twenty files with thirty matches each."""
    for number in range(20):
        (tmp_path / f"f{number:02}.txt").write_text(
            "needle in a line\n" * 30, encoding="utf-8", newline="\n"
        )
    return Workspace(tmp_path)


async def test_thins_out_evenly_to_fit(busy: Workspace) -> None:
    report = await run(busy, Query("needle"), max_tokens=500)
    assert report.text.count("needle") == 20 * 3
    assert "… 27 more" in report.text
    assert report.text.endswith("[at most 3 per file shown; narrow with path or glob for all]")


async def test_falls_back_to_a_file_list(busy: Workspace) -> None:
    report = await run(busy, Query("needle"), max_tokens=50)
    assert "Too many to show lines, so files only:\nf00.txt (30)" in report.text
    assert report.text.endswith("more files; narrow with path or glob]")


async def test_says_when_the_count_is_incomplete(
    busy: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ripgrep, "MAX_HITS", 40)
    assert (await run(busy, Query("needle"))).text.startswith("40+ matches in 2 files")
