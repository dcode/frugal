"""Keeps count of the tokens each tool returned and avoided, so that savings can be checked."""

import asyncio
import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import structlog

from frugal_mcp.budget import estimate_tokens
from frugal_mcp.report import Report

log = structlog.get_logger()


@dataclass(slots=True)
class Totals:
    """Usage of one tool.

    Attributes:
        calls: Number of calls.
        returned: Estimated tokens the agent read.
        baseline: Estimated tokens of the plain alternatives.
        assist: Estimated tokens the assist models read.
    """

    calls: int = 0
    returned: int = 0
    baseline: int = 0
    assist: int = 0

    @property
    def saved(self) -> int:
        """Estimated tokens the agent did not have to read. Negative if a tool cost more."""
        return self.baseline - self.returned


def ledger_path(environ: Mapping[str, str] = os.environ) -> Path:
    """Work out where usage is recorded.

    Args:
        environ: The process environment.

    Returns:
        A file in the user's state directory, where ``frugal-mcp stats`` finds it no matter
        which agent host ran the server.
    """
    base = environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(base).expanduser() / "frugal-mcp" / "usage.jsonl"


class Ledger:
    """A file with one line per tool call: sizes only, never content, paths or questions."""

    def __init__(self, path: Path) -> None:
        """Use a ledger file; it is created on the first call.

        Args:
            path: Where it is.
        """
        self.path = path

    async def record(self, tool: str, report: Report) -> None:
        """Add a tool call. A failure to write is logged and otherwise ignored.

        Args:
            tool: Name of the tool.
            report: What it returned.
        """
        entry = {
            "at": round(time.time()),
            "tool": tool,
            "returned": estimate_tokens(report.text),
            "baseline": report.baseline,
            "assist": report.assist_tokens,
        }
        try:
            await asyncio.to_thread(self._append, json.dumps(entry))
        except OSError as exc:
            log.warning("usage not recorded", path=str(self.path), error=str(exc))

    def _append(self, line: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")

    def totals(self, since: float = 0) -> dict[str, Totals]:
        """Add up the recorded calls.

        Args:
            since: Ignore calls before this Unix time.

        Returns:
            Totals per tool.
        """
        result: dict[str, Totals] = {}
        if not self.path.exists():
            return result
        for line in self.path.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if entry["at"] >= since:
                totals = result.setdefault(entry["tool"], Totals())
                totals.calls += 1
                totals.returned += entry["returned"]
                totals.baseline += entry["baseline"]
                totals.assist += entry["assist"]
        return result
