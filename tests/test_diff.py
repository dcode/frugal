"""Tests for the digest of diffs. The samples are what git and GNU diff really print."""

from pathlib import Path

import pytest

from frugal_mcp.diff import MAX_OTHER_TEXT, condense_diff
from frugal_mcp.digest import digest
from frugal_mcp.workspace import Workspace

HEADERS = """\
diff --git a/del.txt b/del.txt
deleted file mode 100644
index 286c5f5..0000000
--- a/del.txt
+++ /dev/null
@@ -1 +0,0 @@
-gone
diff --git a/empty.txt b/empty.txt
new file mode 100644
index 0000000..e69de29
diff --git "a/gr\\303\\274n datei.py" "b/gr\\303\\274n datei.py"
index 7d4290a..407de30 100644
--- "a/gr\\303\\274n datei.py"\t
+++ "b/gr\\303\\274n datei.py"\t
@@ -1 +1 @@
-x = 1
+x = 2
diff --git a/logo.png b/logo.png
index badc806..29a070e 100644
Binary files a/logo.png and b/logo.png differ
diff --git a/icon.png b/icon.png
index badc806..29a070e 100644
GIT binary patch
literal 5
McmZQb%FHtY00Y(mYybcN

literal 4
LcmZQb%FF`*0%`#|

diff --git a/run.sh b/run.sh
old mode 100644
new mode 100755
diff --git a/ren.txt b/sub.txt
similarity index 90%
rename from ren.txt
rename to sub.txt
index e8823e1..5401050 100644
--- a/ren.txt
+++ b/sub.txt
@@ -14,3 +14,3 @@ heading
 14
-15
+fifteen
 16
"""

CONFLICT = """\
diff --cc a.txt
index ddc897f,a623a0b..0000000
--- a/a.txt
+++ b/a.txt
@@@ -1,3 -1,3 +1,8 @@@
  one
++<<<<<<< HEAD
 +TWO
 +three
++=======
+ 2
 -three
++three
++>>>>>>> main
"""


def body(text: str, max_tokens: int = 2000) -> list[str]:
    """Condense a diff and leave out the line of totals."""
    result = condense_diff(text, max_tokens)
    assert result is not None
    return result.splitlines()[1:]


def git(name: str, *lines: str, old: int | None = None, context: str = "") -> str:
    """Build the diff of one file with one hunk."""
    before = sum(not line.startswith("+") for line in lines) if old is None else old
    after = sum(not line.startswith("-") for line in lines)
    return "\n".join(
        [
            f"diff --git a/{name} b/{name}",
            f"--- a/{name}",
            f"+++ b/{name}",
            f"@@ -1,{before} +1,{after} @@{context and ' ' + context}",
            *lines,
            "",
        ]
    )


def test_every_kind_of_file_header() -> None:
    result = condense_diff(HEADERS, 2000)
    assert result is not None
    assert result.splitlines() == [
        "44 lines, diff of 7 files, +2 -3 "
        "([a-b]: lines of this diff; @@ n: line of the changed file)",
        "del.txt +0 -1, deleted [1-7]",
        "@@ 0",
        "-gone",
        "empty.txt new [8-9]",
        "grün datei.py +1 -1 [11-17]",
        "@@ 1",
        "-x = 1",
        "+x = 2",
        "logo.png binary [18-20]",
        "icon.png binary [21-29]",
        "run.sh mode 100755 [30-32]",
        "sub.txt +1 -1, was ren.txt [33-44]",
        "@@ 15 heading",
        "-15",
        "+fifteen",
    ]


def test_changed_lines_that_look_like_headers() -> None:
    lines = ("--- old comment", "+++ new comment", " SELECT 1;")
    text = git("q.sql", *lines) + git("z.sql", "+x")
    assert body(text) == [
        "q.sql +1 -1 [1-7]",
        "@@ 1",
        "--- old comment",
        "+++ new comment",
        "z.sql +1 -0 [8-12]",
        "@@ 1",
        "+x",
    ]


def test_merge_conflict() -> None:
    assert body(CONFLICT)[:4] == [
        "a.txt +7 -1, merge conflict [1-14]",
        "@@ 2",
        "++<<<<<<< HEAD",
        " +TWO",
    ]


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("diff --git x/a.py x/a.py\n--- x/a.py\n+++ x/a.py\n", "x/a.py"),
        ("diff --git i/a.py w/a.py\n--- i/a.py\n+++ w/a.py\n", "a.py"),
        ("diff --git a/a.py b/other.py\n--- a/a.py\n+++ b/other.py\n", "other.py"),
        ("diff --git old/a.py new/a.py\n--- old/a.py\n+++ new/a.py\n", "new/a.py"),
        ("--- a/a.py\n+++ b/a.py\n", "a.py"),
        ("--- a/x.py\n+++ a/x.py\n", "a/x.py"),
        (
            "diff -ru old/f new/f\n--- old/f\t2026-12-30 19:40\n+++ new/f\t2026-12-30 19:41\n",
            "new/f",
        ),
        ("Index: a.py\n=====\n--- a.py\t(revision 1)\n+++ a.py\t(working copy)\n", "a.py"),
    ],
)
def test_names_in_every_style(header: str, name: str) -> None:
    assert body(f"{header}@@ -1 +1 @@\n-1\n+2\n")[0].startswith(f"{name} +1 -1 [")


def test_files_added_and_removed_without_git() -> None:
    added = "--- /dev/null\n+++ b/n.py\n@@ -0,0 +1 @@\n+1\n"
    text = f"{added}--- a/o.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-2\n"
    assert body(text) == [
        "n.py +1 -0, new [1-4]",
        "@@ 1",
        "+1",
        "o.py +0 -1, deleted [5-8]",
        "@@ 0",
        "-2",
    ]


def test_commits_are_named_with_their_subject() -> None:
    log = (
        "commit 574665141c78a374 (HEAD -> main)\nAuthor: t <t@example.com>\n\n    Second\n\n"
        f"    Body.\n\n{git('a.py', '+2')}\n"
        f"commit 0123456789abcdef\nMerge: 1 2\n\n    Merge\n\ncommit 45ec67545f00\n\n    First\n\n"
        f"{git('a.py', '+1')}"
    )
    result = condense_diff(log, 2000)
    assert result is not None
    assert "diff of 1 files in 3 commits, +2 -0" in result
    assert [line for line in result.splitlines() if line.startswith("commit")] == [
        "commit 574665141c Second",
        "commit 45ec67545f First",
    ]


def test_mailed_patch_and_short_log() -> None:
    patch = (
        "From 574665141c78a3749092c227688cb8e4f2071c0e Mon Sep 17 00:00:00 2001\n"
        "From: t <t@example.com>\nSubject: [PATCH 1/2] Do it\n\n---\n a.py | 1 +\n\n"
        f"{git('a.py', '+1')}-- \n2.43.0\n"
    )
    assert body(patch)[0] == "commit 574665141c Do it"
    short = f"5746651 Second\n{git('a.py', '+2')}45ec675 Merge\n0123456 First\n{git('a.py', '+1')}"
    assert [line for line in body(short) if line.startswith("commit")] == [
        "commit 5746651 Second",
        "commit 0123456 First",
    ]
    assert body(f"{git('a.py', '+1')}45ec675 Empty\n") == ["a.py +1 -0 [1-5]", "@@ 1", "+1"]


def test_other_text_is_never_hidden() -> None:
    text = (
        "warning: in the working copy of 'a.py', LF will be replaced\nwarning: and again\n"
        f"{git('a.py', '+1')}Only in new: b\n1234567 tests failed\nbye\n"
    )
    assert body(text) == [
        "1: warning: in the working copy of 'a.py', LF will be replaced  [x2]",
        "8: Only in new: b",
        "9: 1234567 tests failed",
        "10: bye",
        "a.py +1 -0 [3-7]",
        "@@ 1",
        "+1",
    ]
    assert body(f"warning: one\n{git('a.py', '+1')}")[0] == "1: warning: one"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "ok\n" + git("a.py", "+1"),
        "20261230 started\n20261230 done\n",
        "commit 574665141c78a374\n\n    No diff\n",
        git("a.py", "+1") + "a log line\n" * (MAX_OTHER_TEXT + 1),
        # git diff --word-diff
        "diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1,2 +1,2 @@\none\n[-two-]{+2+}\n",
    ],
)
def test_everything_else_is_a_log(text: str) -> None:
    assert condense_diff(text, 1000) is None


def test_hunk_that_is_cut_off_or_has_lost_its_spaces() -> None:
    text = "--- a/a\n+++ b/a\n@@ -1,4 +1,9 @@\n one\n\n-two\n\\ No newline at end of file\n+2\n"
    assert body(text) == ["a +1 -1 [1-8]", "@@ 3", "-two", "+2"]


def test_colors_are_ignored() -> None:
    assert body(git("a.py", "\x1b[32m+1\x1b[m", old=0)) == ["a.py +1 -0 [1-5]", "@@ 1", "+1"]


def test_same_change_in_many_files_is_shown_once() -> None:
    names = [f"{name}.tf" for name in "abcdef"]
    text = "".join(git(name, f"{' ' * n}-v = 1".strip(), "+v = 2") for n, name in enumerate(names))
    assert body(text) == [
        "a.tf +1 -1 [1-6]",
        "@@ 1 [x6, also in b.tf, c.tf, d.tf and 2 more]",
        "-v = 1",
        "+v = 2",
        "b.tf +1 -1, 1 changes shown at another file [7-12]",
        "c.tf +1 -1, 1 changes shown at another file [13-18]",
        "d.tf +1 -1, 1 changes shown at another file [19-24]",
        "e.tf +1 -1, 1 changes shown at another file [25-30]",
        "f.tf +1 -1, 1 changes shown at another file [31-36]",
    ]


def test_a_repeated_change_stays_with_the_most_important_file() -> None:
    text = git(".github/ci.yml", "+v = 2") + git("main.tf", "+v = 2")
    assert body(text) == [
        ".github/ci.yml +1 -0, 1 changes shown at another file [1-5]",
        "main.tf +1 -0 [6-10]",
        "@@ 1 [x2, also in .github/ci.yml]",
        "+v = 2",
    ]


def test_layout_is_counted_but_not_shown() -> None:
    text = git("a.tf", "-a = 1", "+a   = 1", " x", "-f(a,", "-  b)", "+f(a, b)", " y", "+z")
    assert body(text) == ["a.tf +3 -3, 2 changes of only whitespace [1-12]", "@@ 5", "+z"]


def test_long_changes_show_what_they_define() -> None:
    added = ["+import os", "+", "+def f():", *["+    x()"] * 40, "+class A:", "+}"]
    assert body(git("a.py", *added), 30) == [
        "a.py +45 -0 [1-49]",
        "@@ 1",
        "+def f():",
        "+class A:",
        "… 43 more lines around these",
    ]


def test_a_long_change_shows_both_new_and_old_lines() -> None:
    lines = [f"-old {n}" for n in range(50)] + [f"+new {n}" for n in range(50)]
    result = body(git("a.py", *lines), 60)
    assert "-old 0" in result
    assert "+new 0" in result
    assert result[-1].endswith("more lines around these")


def test_realigned_lines_come_last() -> None:
    before = [f"-{letter} = 1" for letter in "abcdefgh"]
    after = [f"+{letter}    = 1" for letter in "abcdefgh"]
    result = body(git("a.tf", *before, *after, "+long = 3"), 30)
    assert "+long = 3" in result
    assert "+h    = 1" not in result


@pytest.mark.parametrize(
    ("max_tokens", "files"),
    [
        (60, "src"),
        (170, "src tests .github"),
        (250, "src tests .github docs"),
        (5000, "src tests .github docs uv.lock"),
    ],
)
def test_what_matters_most_gets_the_budget(max_tokens: int, files: str) -> None:
    text = "".join(
        git(name, *(f"+{name} line {number}" for number in range(9)))
        for name in (".github/ci.yml", "docs/a.md", "src/a.py", "tests/test_a.py", "uv.lock")
    )
    shown = {line[1:].split()[0].split("/")[0] for line in body(text, max_tokens) if line[0] == "+"}
    assert shown == set(files.split())


def test_files_that_do_not_fit_are_summed_up() -> None:
    text = "".join(git(f"src/{n % 12}/{n}.py", f"+{n}") for n in range(100)) + git(
        "main.py", *(f"+{n}" for n in range(9))
    )
    result = body(text, 300)
    named = sum(line.startswith("src/") for line in result)
    assert "main.py +9 -0 [501-513]" in result
    assert result[-1].startswith(f"… {100 - named} more files, +{100 - named} -0, in src/")
    assert result[-1].endswith("and 4 more")
    assert len("\n".join(result)) < 300 * 3.6


def test_commits_count_against_the_budget() -> None:
    log = "".join(
        f"commit {n:040x}\n\n    {'Subject ' * 8}\n\n{git(f'{n}.py', f'+{n}')}" for n in range(60)
    )
    assert len("\n".join(body(log, 300))) < 300 * 3.6


def test_one_file_is_always_named() -> None:
    assert body(git("a" * 90, "+1"), 5) == [f"{'a' * 90} +1 -0, 1 changes not shown [1-5]"]


async def test_digest_recognizes_a_diff(tmp_path: Path) -> None:
    (tmp_path / "x.diff").write_text(git("a.py", "+1"), encoding="utf-8", newline="\n")
    report = await digest(Workspace(tmp_path), "x.diff", 100)
    assert report.text.startswith("x.diff: 5 lines, diff of 1 files, +1 -0 (")
