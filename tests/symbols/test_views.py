"""Tests for the symbol and outline tools, including which uses are found."""

from pathlib import Path

import pytest

from frugal_mcp.errors import InputError
from frugal_mcp.report import Report
from frugal_mcp.symbols.index import SymbolIndex
from frugal_mcp.symbols.views import Want, lookup, outline
from frugal_mcp.workspace import Workspace


async def look(
    workspace: Workspace, name: str, want: Want = "refs", path: str = ".", max_tokens: int = 1500
) -> Report:
    return await lookup(SymbolIndex(), workspace, name, path, want, max_tokens)


async def test_python_uses_leave_out_comments_strings_and_the_definition(
    workspace: Workspace,
) -> None:
    report = await look(workspace, "build")
    assert report.text == (
        "function build  app/urls.py:1-2\n"
        "  def build(name: str) -> str\n"
        "3 references in 1 files, matched by name:\n"
        "app/web.py: top level 1; Site.home 12; build_all 18"
    )
    assert report.baseline > 0


async def test_files_that_only_mention_a_name_are_not_listed(workspace: Workspace) -> None:
    (workspace.root / "app" / "notes.py").write_text("# build it\n", encoding="utf-8", newline="\n")
    assert "notes.py" not in (await look(workspace, "build")).text


@pytest.mark.parametrize(
    ("name", "uses"),
    [
        (
            "var.region",
            {"infra/main.tf: local.zone 7; module.net 16", "infra/prod.tfvars: top level 1"},
        ),
        ("local.zone", {"infra/main.tf: aws_instance.web 11"}),
        ("aws_instance.web", {"infra/main.tf: output.web_id 20"}),
        ("output.vpc_id", {"infra/use.tf: x.y 6"}),
        ("provider.aws.west", {"infra/use.tf: x.y 7"}),
        ("module.net", {"infra/use.tf: x.y 6"}),
        ("port", {"site.yml: Show port 10", "roles/nginx/templates/nginx.conf.j2: top level 1"}),
        ("nginx", {"site.yml: Web servers 6"}),
        (
            "Restart nginx",
            {"roles/nginx/tasks/main.yml: nginx : Install nginx 5; nginx : Write config 15"},
        ),
        ("installed", {"roles/nginx/tasks/main.yml: nginx : Configure 8"}),
    ],
)
async def test_uses(workspace: Workspace, name: str, uses: set[str]) -> None:
    lines = set((await look(workspace, name)).text.splitlines())
    assert uses <= lines


async def test_nothing_refers_to_a_task(workspace: Workspace) -> None:
    text = (await look(workspace, "nginx : Install nginx")).text
    assert text.startswith("task nginx : Install nginx  roles/nginx/tasks/main.yml:1-5")
    assert text.endswith("no references found")


async def test_unknown_names_get_suggestions(workspace: Workspace) -> None:
    assert "Similar names: build" in (await look(workspace, "biuld")).text
    assert (await look(workspace, "zzzz")).text.endswith("Try the search tool.")


async def test_looking_in_one_file_still_finds_uses_elsewhere(workspace: Workspace) -> None:
    text = (await look(workspace, "build", path="app/urls.py")).text
    assert "app/web.py: " in text


async def test_body_is_exact_source(workspace: Workspace) -> None:
    report = await look(workspace, "Site.home", "body")
    assert report.text == (
        "method Site.home  app/web.py:9-12\n"
        "    @property\n"
        "    def home(self) -> str:\n"
        "        # build is only mentioned here\n"
        '        return build("home")'
    )


@pytest.fixture
def crowded(tmp_path: Path) -> Workspace:
    """The same names in many files."""
    for number in range(30):
        text = "def f():\n    a = 1\n    b = 2\n\n\ndef user_of_f():\n" + "    f()\n" * 10
        (tmp_path / f"m{number:02}.py").write_text(text, encoding="utf-8", newline="\n")
    return Workspace(tmp_path)


@pytest.mark.parametrize(
    ("max_tokens", "row"),
    [
        (600, "m00.py: user_of_f 7,8,9,10,11,12,13,14,15,16"),
        (350, "m00.py: 7,8,9,10,11,12,13,14,15,16"),
        (200, "m00.py: 10x"),
    ],
)
async def test_detail_shrinks_with_the_budget(
    crowded: Workspace, max_tokens: int, row: str
) -> None:
    assert row in (await look(crowded, "m00.f", max_tokens=max_tokens)).text.splitlines()


async def test_says_what_did_not_fit(crowded: Workspace) -> None:
    refs = (await look(crowded, "f", max_tokens=100)).text
    assert "more definitions; use a qualified name or a path]" in refs
    assert refs.endswith("more files; narrow with path]")
    bodies = (await look(crowded, "f", "body", max_tokens=10)).text
    assert bodies.endswith("[28 more definitions; use a qualified name]")
    cut = (await look(crowded, "m00.f", "body", max_tokens=3)).text
    assert cut.endswith("def f():\n[2 more lines, from 2]")


async def test_outline_of_python(workspace: Workspace) -> None:
    report = await outline(SymbolIndex(), workspace, "app/web.py", 1500)
    assert report.text.splitlines() == [
        "app/web.py, 18 lines",
        "4-12 class Site",
        '  7-7 name: str = "x"',
        "  9-12 def home(self) -> str",
        "15-18 def build_all(names: list[str]) -> list[str]",
    ]


async def test_outline_of_other_languages(workspace: Workspace) -> None:
    terraform = (await outline(SymbolIndex(), workspace, "infra/main.tf", 1500)).text
    assert '1-4 var.region (type = string, default = "us-east-1")' in terraform
    assert "10-12 resource aws_instance.web" in terraform
    tasks = (await outline(SymbolIndex(), workspace, "roles/nginx/tasks/main.yml", 1500)).text
    assert "role" not in tasks.splitlines()[1]
    headings = (await outline(SymbolIndex(), workspace, "README.md", 1500)).text.splitlines()
    assert headings == [
        "README.md, 11 lines",
        "1-11 heading Title",
        "  5-10 heading Usage",
        "  11-11 heading License",
    ]


async def test_outline_leaves_out_nested_symbols_first(workspace: Workspace) -> None:
    text = (await outline(SymbolIndex(), workspace, "app/web.py", 20)).text
    assert text.splitlines()[1:] == [
        "4-12 class Site",
        "15-18 def build_all(names: list[str]) -> list[str]",
        "[2 more, nested deeper or further down]",
    ]


async def test_outline_of_a_directory(workspace: Workspace) -> None:
    text = (await outline(SymbolIndex(), workspace, ".", 1500)).text
    assert "app/web.py: Site, build_all" in text.splitlines()
    assert "2 class" not in text
    assert "1 class" in text.splitlines()[0]
    short = (await outline(SymbolIndex(), workspace, ".", 20)).text
    assert short.endswith("more files; outline a subdirectory]")


async def test_outline_says_what_it_supports(workspace: Workspace) -> None:
    (workspace.root / "empty").mkdir()
    (workspace.root / "Makefile").write_text("all:\n", encoding="utf-8", newline="\n")
    text = (await outline(SymbolIndex(), workspace, "empty", 100)).text
    assert text.startswith("Nothing to outline; supported: .py")
    with pytest.raises(InputError, match="No outline for this kind of file; supported"):
        await outline(SymbolIndex(), workspace, "Makefile", 100)
    with pytest.raises(InputError, match=r"No outline for \.j2"):
        await outline(SymbolIndex(), workspace, "roles/nginx/templates/nginx.conf.j2", 100)
