"""Python definitions, found with tree-sitter so that half-edited files still work."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import tree_sitter_python
from tree_sitter import Language, Node, Parser

from frugal_mcp.budget import one_line
from frugal_mcp.symbols.model import Symbol

LANGUAGE = Language(tree_sitter_python.language())

# Statements whose blocks can hold definitions that belong to the enclosing scope, such as
# ``if TYPE_CHECKING:`` or ``try: ... except ImportError:``.
_TRANSPARENT = ("_statement", "_clause", "block")


@dataclass(frozen=True, slots=True)
class _Scope:
    path: Path
    names: tuple[str, ...] = ()
    kind: str = "module"

    def symbol(self, kind: str, node: Node, name: str, signature: str, first: Node) -> Symbol:
        return Symbol(
            kind=kind,
            name=name,
            qualname=".".join((*self.names, name)),
            path=self.path,
            line=node.start_point.row + 1,
            end=node.end_point.row + 1,
            signature=signature,
            start=first.start_point.row + 1,
            depth=len(self.names),
        )


def extract(path: Path, source: bytes) -> list[Symbol]:
    """Find the definitions in a Python file.

    Args:
        path: Absolute path of the file.
        source: Its content.

    Returns:
        Classes, functions, methods, type aliases, and module- and class-level assignments.
    """
    return list(_walk(Parser(LANGUAGE).parse(source).root_node, _Scope(path)))


def is_code(node: Node) -> bool:
    """Tell whether a position is a use of a name rather than text that mentions it.

    Args:
        node: The smallest syntax node at the position.

    Returns:
        False inside comments and strings; true in the code parts of f-strings.
    """
    return node.type == "identifier"


def _text(node: Node | None) -> str:
    return node.text.decode(errors="replace") if node and node.text else ""


def _walk(parent: Node | None, scope: _Scope) -> Iterator[Symbol]:
    for child in parent.named_children if parent else ():
        node = child.child_by_field_name("definition") or child
        match node.type:
            case "function_definition" | "class_definition":
                yield from _definition(node, child, scope)
            case "type_alias_statement":
                name = _text(node.child_by_field_name("left")).split("[")[0]
                yield scope.symbol("type", node, name, one_line(_text(node)), child)
            case "expression_statement" if scope.kind != "function":
                yield from _assignment(node, scope)
            case kind if kind.endswith(_TRANSPARENT):
                yield from _walk(node, scope)


def _definition(node: Node, outer: Node, scope: _Scope) -> Iterator[Symbol]:
    name = _text(node.child_by_field_name("name"))
    kind = "class" if node.type == "class_definition" else "function"
    body = node.child_by_field_name("body")
    header = node.text[: body.start_byte - node.start_byte] if node.text and body else b""
    # Comments between the header and the body belong to neither.
    signature = one_line(header.decode(errors="replace").split("  #")[0]).rstrip(":")
    signature = signature.replace("( ", "(").replace(", )", ")")
    shown_kind = "method" if kind == "function" and scope.kind == "class" else kind
    yield scope.symbol(shown_kind, node, name, signature, outer)
    yield from _walk(body, _Scope(scope.path, (*scope.names, name), kind))


def _assignment(node: Node, scope: _Scope) -> Iterator[Symbol]:
    target = node.named_children[0]
    left = target.child_by_field_name("left")
    if target.type == "assignment" and left and left.type == "identifier":
        kind = "attribute" if scope.kind == "class" else "variable"
        yield scope.symbol(kind, node, _text(left), one_line(_text(target)), node)
