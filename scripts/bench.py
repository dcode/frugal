"""Measure what symbol lookups save compared with grep and with reading files.

For a random sample of definitions in a real repository, compares the size of:

- ``symbol`` with the output of a plain search for the name;
- ``symbol`` with ``want="body"`` with the whole file that holds the definition;
- ``outline`` with the whole file.

Usage: uv run python scripts/bench.py <repository>...
"""

import asyncio
import random
import statistics
import sys
import time
from pathlib import Path

from frugal_mcp.budget import HOST_OUTPUT_TOKENS, estimate_tokens
from frugal_mcp.ripgrep import Query
from frugal_mcp.search import search
from frugal_mcp.symbols.index import SymbolIndex
from frugal_mcp.symbols.views import lookup, outline
from frugal_mcp.workspace import Workspace

SAMPLE = 60
UNLIMITED = 10**9


def _row(what: str, ours: list[int], theirs: list[int]) -> str:
    smaller = sum(a < b for a, b in zip(ours, theirs, strict=True))
    return (
        f"  {what:<26} median {statistics.median(ours):>6.0f} vs {statistics.median(theirs):>6.0f}"
        f"   total {sum(ours):>7,} vs {sum(theirs):>9,}   smaller in {smaller}/{len(ours)}"
    )


async def measure(root: Path) -> None:
    """Print the comparison for one repository."""
    workspace = Workspace(root)
    index = SymbolIndex()
    started = time.perf_counter()
    symbols = await index.of_directory(workspace.root)
    cold = time.perf_counter() - started
    started = time.perf_counter()
    await index.of_directory(workspace.root)
    warm = time.perf_counter() - started
    files = {symbol.path for symbol in symbols}
    print(f"{root.name}: {len(symbols):,} symbols in {len(files)} files; ", end="")
    print(f"index {cold * 1000:.0f} ms, again {warm * 1000:.0f} ms")

    # Seeded, so that runs can be compared.
    picker = random.Random(1)  # noqa: S311 - a sample, not a secret
    named = [s for s in symbols if s.kind not in ("key", "play", "attribute")]
    refs, greps, bodies, whole, latency = [], [], [], [], []
    for symbol in picker.sample(named, min(SAMPLE, len(named))):
        started = time.perf_counter()
        report = await lookup(index, workspace, symbol.qualname, ".", "refs", 1500)
        latency.append(time.perf_counter() - started)
        refs.append(estimate_tokens(report.text))
        plain = await search(
            workspace, Query(symbol.name, literal=True), ".", files_only=False, max_tokens=UNLIMITED
        )
        greps.append(plain.baseline)
        report = await lookup(index, workspace, symbol.qualname, str(symbol.path), "body", 20_000)
        bodies.append(estimate_tokens(report.text))
        whole.append(min(estimate_tokens(symbol.path.read_text()), HOST_OUTPUT_TOKENS))
    print(_row("refs vs rg <name>", refs, greps))
    print(_row("body vs whole file", bodies, whole))

    outlines, sources = [], []
    for path in picker.sample(sorted(files), min(SAMPLE, len(files))):
        report = await outline(index, workspace, str(path), 1500)
        outlines.append(estimate_tokens(report.text))
        sources.append(report.baseline)
    print(_row("outline vs whole file", outlines, sources))
    print(f"  symbol lookup: median {statistics.median(latency) * 1000:.0f} ms")


if __name__ == "__main__":
    for name in sys.argv[1:]:
        asyncio.run(measure(Path(name).resolve()))
