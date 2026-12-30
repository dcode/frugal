"""Terraform (and other HCL) definitions, found with tree-sitter."""

from collections.abc import Iterator
from pathlib import Path

import tree_sitter_hcl
from tree_sitter import Language, Node, Parser

from frugal_mcp.budget import one_line
from frugal_mcp.symbols.model import Symbol

LANGUAGE = Language(tree_sitter_hcl.language())

# How a block is written when it is referred to, where that differs from its own keyword.
_PREFIXES = {"resource": "", "variable": "var."}

# Arguments that say most about a block; the rest can be read on demand.
_TELLING = {"variable": ("type", "default"), "module": ("source", "version"), "output": ("value",)}


def extract(path: Path, source: bytes) -> list[Symbol]:
    """Find the definitions in an HCL file.

    Args:
        path: Absolute path of the file.
        source: Its content.

    Returns:
        One symbol per labeled block and per local value. Unlabeled blocks, such as
        ``terraform`` and ``moved``, cannot be referred to and are left out.
    """
    root = Parser(LANGUAGE).parse(source).root_node
    return [
        symbol
        for body in _children(root, "body")
        for block in _children(body, "block")
        for symbol in _block(block, path)
    ]


def is_code(node: Node) -> bool:
    """Tell whether a position is a reference rather than text that mentions it.

    Args:
        node: The smallest syntax node at the position.

    Returns:
        False inside comments. References in string templates do count.
    """
    return node.type not in ("comment", "template_literal")


def _children(node: Node, kind: str) -> list[Node]:
    return [child for child in node.named_children if child.type == kind]


def _text(node: Node) -> str:
    return (node.text or b"").decode(errors="replace")


def _value(attribute: Node) -> str:
    return _text(attribute).split("=", 1)[1].strip()


def _arguments(block: Node) -> dict[str, Node]:
    return {
        _text(attribute.named_children[0]): attribute
        for body in _children(block, "body")
        for attribute in _children(body, "attribute")
    }


def _block(block: Node, path: Path) -> Iterator[Symbol]:
    keyword = _text(block.named_children[0])
    arguments = _arguments(block)
    if keyword == "locals":
        for name, attribute in arguments.items():
            yield _symbol("local", name, f"local.{name}", path, attribute, _value(attribute))
        return
    # Labels are normally quoted strings, but HCL allows bare words.
    labels = [_text(label).strip('"') for label in _children(block, "string_lit")] or [
        _text(label) for label in _children(block, "identifier")[1:]
    ]
    if not labels:
        return
    if keyword == "provider" and "alias" in arguments:
        labels.append(_value(arguments["alias"]).strip('"'))
    qualname = _PREFIXES.get(keyword, f"{keyword}.") + ".".join(labels)
    telling = [_text(arguments[key]) for key in _TELLING.get(keyword, ()) if key in arguments]
    yield _symbol(keyword, labels[-1], qualname, path, block, ", ".join(telling))


def _symbol(kind: str, name: str, qualname: str, path: Path, node: Node, signature: str) -> Symbol:
    return Symbol(
        kind=kind,
        name=name,
        qualname=qualname,
        path=path,
        line=node.start_point.row + 1,
        end=node.end_point.row + 1,
        signature=one_line(signature),
    )
