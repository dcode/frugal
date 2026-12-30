"""Tests for the usage ledger."""

import json
import time
from pathlib import Path

import pytest

from frugal_mcp.ledger import Ledger, Totals, ledger_path
from frugal_mcp.report import Report


def test_where_it_is() -> None:
    assert ledger_path({"XDG_STATE_HOME": "/s"}) == Path("/s/frugal-mcp/usage.jsonl")
    assert ledger_path({}) == Path.home() / ".local" / "state" / "frugal-mcp" / "usage.jsonl"


async def test_adds_up_calls_per_tool(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "new" / "usage.jsonl")
    assert ledger.totals() == {}
    await ledger.record("search", Report("x" * 36, baseline=100))
    await ledger.record("search", Report("x" * 36, baseline=5))
    await ledger.record("ask", Report("x", baseline=50, assist_tokens=70))
    totals = ledger.totals()
    assert totals == {"search": Totals(2, 20, 105, 0), "ask": Totals(1, 1, 50, 70)}
    assert totals["search"].saved == 85
    assert ledger.totals(since=time.time() + 60) == {}


async def test_records_sizes_but_no_content(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "usage.jsonl")
    await ledger.record("search", Report("private", baseline=1))
    assert json.loads(ledger.path.read_text(encoding="utf-8")).keys() == {
        "at",
        "tool",
        "returned",
        "baseline",
        "assist",
    }


async def test_a_failure_to_write_is_only_logged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "file").write_text("", encoding="utf-8", newline="\n")
    await Ledger(tmp_path / "file" / "usage.jsonl").record("search", Report("x", 1))
    assert "usage not recorded" in capsys.readouterr().out
