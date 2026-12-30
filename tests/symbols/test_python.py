"""Tests for finding definitions in Python source."""

from pathlib import Path

from frugal_mcp.symbols.model import Symbol
from frugal_mcp.symbols.python import extract

SOURCE = b'''\
import x

type Pair[T] = tuple[T, T]
LIMIT: int = 3
a, b = 1, 2
print("not a definition")

if x:
    try:
        import fast
    except ImportError:
        def fast(): ...


@decorate
@again(1)
class Outer(Base):  # why
    """Doc."""

    field: str
    size = 1
    self.x = 2

    async def run(
        self,
        n: int,
    ) -> None:
        local = 1

        def inner(): ...

    class Nested:
        pass


def broken(:
'''


def found() -> dict[str, Symbol]:
    return {symbol.qualname: symbol for symbol in extract(Path("/m.py"), SOURCE)}


def test_finds_every_kind_of_definition() -> None:
    kinds = {name: symbol.kind for name, symbol in found().items()}
    assert (
        kinds.items()
        >= {
            "Pair": "type",
            "LIMIT": "variable",
            "fast": "function",
            "Outer": "class",
            "Outer.field": "attribute",
            "Outer.size": "attribute",
            "Outer.run": "method",
            "Outer.run.inner": "function",
            "Outer.Nested": "class",
        }.items()
    )
    assert not {"a", "Outer.run.local", "x"} & kinds.keys()


def test_positions_include_decorators() -> None:
    outer = found()["Outer"]
    assert (outer.first, outer.line, outer.end, outer.depth) == (15, 17, 33, 0)
    assert found()["Outer.run"].depth == 1


def test_signatures_are_one_line_without_the_body() -> None:
    assert found()["Outer"].signature == "class Outer(Base)"
    assert found()["Outer.run"].signature == "async def run(self, n: int) -> None"
    assert found()["Pair"].signature == "type Pair[T] = tuple[T, T]"
