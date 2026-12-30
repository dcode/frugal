"""Tests for the log digest."""

from pathlib import Path

import pytest

from frugal_mcp import digest as module
from frugal_mcp.digest import condense, digest
from frugal_mcp.errors import InputError
from frugal_mcp.workspace import Workspace

ANSIBLE = (
    "PLAY [web] ***\n\nTASK [Gathering Facts] ***\n"
    + "".join(f"ok: [web{number}]\n" for number in range(40))
    + "\nTASK [nginx : Install nginx] ***\n"
    + "".join(f"changed: [web{number}]\n" for number in range(39))
    + "fatal: [web39]: FAILED! => {'msg': 'No package'}\n\nPLAY RECAP ***\n"
    + "web0 : ok=2    changed=1    unreachable=0    failed=0\n"
    + "web39 : ok=1    changed=0    unreachable=0    failed=1\n"
)


def test_ansible_run() -> None:
    assert condense(ANSIBLE, 1000).splitlines() == [
        "89 lines, 2 with errors, 0 with warnings",
        "1: PLAY [web] ***",
        "3: TASK [Gathering Facts] ***",
        "4: ok: [web0]  [x40, last at 43]",
        "45: TASK [nginx : Install nginx] ***",
        "46: changed: [web0]  [x39, last at 84]",
        "85: fatal: [web39]: FAILED! => {'msg': 'No package'}",
        "87: PLAY RECAP ***",
        "88: web0 : ok=2    changed=1    unreachable=0    failed=0",
        "89: web39 : ok=1    changed=0    unreachable=0    failed=1",
    ]


def test_errors_and_the_end_survive_a_tight_budget() -> None:
    noise = "".join(f"step {chr(97 + n % 26) * (n // 26 + 1)} fine\n" for n in range(200))
    log = (
        f"{noise}Traceback (most recent call last):\n  File 'a.py', line 1\nBoom: no\n{noise}end\n"
    )
    result = condense(log, 90)
    assert "201: Traceback" in result
    assert "203: Boom: no" in result
    assert result.endswith("404: end")


def test_terraform_error_box_is_kept_whole() -> None:
    log = "\x1b[1mvpc: Refreshing\x1b[0m\n╷\n│ Error: Invalid index\n│\n│   on main.tf line 12\n╵\n"
    assert condense(log, 500).splitlines() == [
        "6 lines, 1 with errors, 0 with warnings",
        "1: vpc: Refreshing",
        "3: │ Error: Invalid index",
        "5: │   on main.tf line 12",
    ]


def test_long_stack_traces_keep_both_ends() -> None:
    frames = "".join(f"  frame {chr(97 + n)}\n" for n in range(26))
    result = condense(f"Traceback x\n{frames}", 72)
    assert "frame a" in result
    assert "frame z" in result
    assert "frame h" not in result


@pytest.mark.parametrize(
    ("line", "errors"),
    [
        ("0 errors, 3 files checked", 0),
        ("unreachable=0 failed=0", 0),
        ("no failures", 0),
        ("ok=1 failed=2", 1),
        ("E   assert 1 == 2", 1),
        ("botocore.exceptions.NoCredentialsError: x", 1),
        ("zsh: command not found: foo", 1),
        ("terror and mirrors", 0),
    ],
)
def test_what_counts_as_an_error(line: str, errors: int) -> None:
    assert condense(line, 100).startswith(f"1 lines, {errors} with errors")


def test_warnings_are_counted_apart_from_errors() -> None:
    log = "WARNING: deprecated\nwarning: error ahead\n"
    assert condense(log, 100).startswith("2 lines, 1 with errors, 1 with warnings")


def test_errors_that_differ_are_never_merged() -> None:
    log = "12:00:01 error: test 1\n12:00:02 error: test 2\n12:00:03 error: test 2\n"
    assert condense(log, 100).splitlines()[1:] == [
        "1: 12:00:01 error: test 1",
        "2: 12:00:02 error: test 2  [x2, last at 3]",
    ]


def test_only_the_last_state_of_a_progress_bar_is_shown() -> None:
    assert condense("10%\r50%\r100% done\r\n\r\n", 100).endswith("1: 100% done")


async def test_digest_reads_a_file(workspace: Workspace) -> None:
    (workspace.root / "x.log").write_text("ok\n", encoding="utf-8", newline="\n")
    report = await digest(workspace, "x.log", 100)
    assert report.text == "x.log: 1 lines, 0 with errors, 0 with warnings\n1: ok"


async def test_progress_bars_and_powershell_output_in_a_file(tmp_path: Path) -> None:
    (tmp_path / "x.log").write_bytes("10%\r100% done\r\nerror: é\r\n".encode("utf-16"))
    report = await digest(Workspace(tmp_path), "x.log", 100)
    assert report.text.splitlines()[1:] == ["1: 100% done", "2: error: é"]


async def test_digest_does_not_claim_more_than_the_host_would_show(tmp_path: Path) -> None:
    (tmp_path / "big.log").write_text("line\n" * 100_000, encoding="utf-8", newline="\n")
    assert (await digest(Workspace(tmp_path), "big.log", 100)).baseline == 13_889


async def test_digest_rejects_what_it_cannot_read(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(InputError, match="is a directory"):
        await digest(workspace, "app", 100)
    monkeypatch.setattr(module, "MAX_BYTES", 1)
    with pytest.raises(InputError, match="use search on it"):
        await digest(workspace, "README.md", 100)
