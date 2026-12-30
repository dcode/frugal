"""Which extractor handles which files, and how each language refers to a symbol."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tree_sitter import Language, Node

from frugal_mcp.ripgrep import Query
from frugal_mcp.symbols import ansible, markdown, python, terraform
from frugal_mcp.symbols.model import Symbol

# Where Ansible variables are used: templates and inventories as well as YAML.
_ANSIBLE_FILES = "*.{yml,yaml,j2,jinja,jinja2,ini,cfg}"


def _python_references(symbol: Symbol) -> list[Query]:
    return [Query(rf"\b{re.escape(symbol.name)}\b", glob="*.{py,pyi}")]


def _terraform_references(symbol: Symbol) -> list[Query]:
    name = re.escape(symbol.name)
    files = "*.{tf,tofu,tfvars,hcl}"
    match symbol.kind:
        case "output":
            return [Query(rf"\bmodule\.[\w-]+(\[[^\]]*\])?\.{name}\b", glob=files)]
        case "provider":
            alias = re.escape(symbol.qualname.removeprefix("provider."))
            return [Query(rf"\bproviders?\s*=.*\b{alias}\b|=\s*{alias}\s*$", glob=files)]
        case "variable":
            assigned = Query(rf"^\s*{name}\s*=", glob="*.tfvars")
            return [Query(rf"\bvar\.{name}\b", glob=files), assigned]
        case _:
            return [Query(rf"\b{re.escape(symbol.qualname)}\b", glob=files)]


def _ansible_references(symbol: Symbol) -> list[Query]:
    name = re.escape(symbol.name)
    match symbol.kind:
        case "role":
            entry = rf"\b(role|name):\s*['\"]?{name}['\"]?\s*$|^\s*-\s*['\"]?{name}['\"]?\s*$"
            return [Query(entry, glob="*.{yml,yaml}")]
        case "handler":
            entry = rf"(\bnotify:|^\s*-)\s*['\"]?{name}['\"]?\s*$"
            return [Query(entry, glob="*.{yml,yaml}")]
        case "var" | "key":
            return [Query(rf"\b{name}\b", glob=_ANSIBLE_FILES)]
        case _:
            # Nothing refers to a play or a task by name.
            return []


@dataclass(frozen=True, slots=True)
class LanguageSupport:
    """What the symbol tools need to know about one language.

    Attributes:
        suffixes: File suffixes it applies to.
        extract: Finds the definitions in a file.
        references: Builds the searches that find uses of a symbol.
        grammar: Tree-sitter grammar for telling code from comments and strings, if any.
        is_code: Says whether a syntax node is a use of a name.
        is_use: Says the same about a position in a line, for languages without a grammar.
        indexed: Whether definitions can be looked up by name, not only outlined.
    """

    suffixes: tuple[str, ...]
    extract: Callable[[Path, bytes], list[Symbol]]
    references: Callable[[Symbol], list[Query]] = lambda _: []
    grammar: Language | None = None
    is_code: Callable[[Node], bool] = lambda _: True
    is_use: Callable[[str, int], bool] = lambda *_: True
    indexed: bool = True


LANGUAGES = (
    LanguageSupport(
        (".py", ".pyi"), python.extract, _python_references, python.LANGUAGE, python.is_code
    ),
    LanguageSupport(
        (".tf", ".tofu", ".hcl"),
        terraform.extract,
        _terraform_references,
        terraform.LANGUAGE,
        terraform.is_code,
    ),
    LanguageSupport((".yml", ".yaml"), ansible.extract, _ansible_references, is_use=ansible.is_use),
    LanguageSupport((".md",), markdown.extract, indexed=False),
)

_BY_SUFFIX = {suffix: language for language in LANGUAGES for suffix in language.suffixes}

INDEXED_GLOBS = tuple(
    f"*{suffix}" for language in LANGUAGES if language.indexed for suffix in language.suffixes
)


def language_of(path: Path) -> LanguageSupport | None:
    """Look up the language of a file.

    Args:
        path: Path of the file.

    Returns:
        Its language support, or None if the file type is not supported.
    """
    return _BY_SUFFIX.get(path.suffix.lower())
