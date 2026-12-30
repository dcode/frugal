"""The symbol record that every extractor produces."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Symbol:
    """One definition.

    Attributes:
        kind: What it is, in the language's own words: ``method``, ``resource``, ``task``.
        name: The last part of its name, such as ``url_for`` or ``web``.
        qualname: The name that tells it apart, written the way the language refers to it:
            ``Flask.url_for``, ``aws_instance.web``, ``var.region``, ``nginx : Install nginx``.
        path: Absolute path of the file.
        line: Line of the definition itself, from 1.
        end: Last line of the definition.
        signature: The definition on one line, without its body.
        start: First line, including decorators; ``line`` if there are none.
        depth: How deeply it is nested in other symbols.
    """

    kind: str
    name: str
    qualname: str
    path: Path
    line: int
    end: int
    signature: str = ""
    start: int = 0
    depth: int = 0

    @property
    def first(self) -> int:
        """First line of the source text that belongs to the symbol."""
        return self.start or self.line
