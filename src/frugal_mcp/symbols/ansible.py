"""Ansible definitions: plays, tasks, handlers, roles and variables.

Nothing marks a YAML file as Ansible, so what a file holds is worked out from Ansible's
directory layout and from the shape of the document. Only the document's structure is read;
tags such as ``!vault`` are never evaluated. In YAML that is not Ansible, the top-level keys
are reported.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from frugal_mcp.budget import one_line
from frugal_mcp.files import decode, to_lines
from frugal_mcp.symbols.model import Symbol

_TASK_DIRS = ("tasks", "handlers")
_VARS_DIRS = ("defaults", "vars", "group_vars", "host_vars")
_ROLE_DIRS = ("tasks", "handlers", "defaults", "vars")
_TASK_LISTS = ("pre_tasks", "tasks", "post_tasks", "handlers", "block", "rescue", "always")
_PLAY_KEYS = ("hosts", "import_playbook", "ansible.builtin.import_playbook")
_TITLE = re.compile(r"\s*(?:-\s+)?name:(?!.*\{\{)\s*")
_SET_FACT = ("set_fact", "ansible.builtin.set_fact")

# Keys of a task that are not the module it runs.
_TASK_KEYWORDS = frozenset(
    """
    action any_errors_fatal args async become become_exe become_flags become_method become_user
    changed_when check_mode collections connection debugger delay delegate_facts delegate_to
    diff environment failed_when ignore_errors ignore_unreachable listen local_action loop
    loop_control module_defaults name no_log notify poll port register remote_user retries
    run_once tags throttle timeout until vars when
    """.split()
)


@dataclass(frozen=True, slots=True)
class _File:
    path: Path
    lines: list[str]
    role: str | None

    def symbol(
        self,
        kind: str,
        name: str,
        key: yaml.Node,
        value: yaml.Node,
        signature: str = "",
        depth: int = 0,
    ) -> Symbol:
        in_role = self.role and kind in ("task", "handler", "block")
        return Symbol(
            kind=kind,
            name=name,
            # The way Ansible prints it: TASK [role : name].
            qualname=f"{self.role} : {name}" if in_role else name,
            path=self.path,
            line=key.start_mark.line + 1,
            end=self._last_line(key.start_mark.line + 1, value),
            signature=signature,
            depth=depth,
        )

    def _last_line(self, first: int, node: yaml.Node) -> int:
        """Find where a node ends; block nodes report the start of whatever follows them."""
        is_block = (
            node.style in ("|", ">")
            if isinstance(node, yaml.ScalarNode)
            else not getattr(node, "flow_style", False)
        )
        last = node.end_mark.line + (0 if is_block else 1)
        while last > first and self.lines[last - 1].strip()[:1] in ("", "#"):
            last -= 1
        return max(first, last)


def extract(path: Path, source: bytes) -> list[Symbol]:
    """Find the definitions in a YAML file.

    Args:
        path: Absolute path of the file.
        source: Its content.

    Returns:
        The definitions; none if the file is not valid YAML or is encrypted with Ansible Vault.
    """
    # A final newline puts the end of the last node where the other ends are.
    text = decode(source) + "\n"
    directory = next((part for part in reversed(path.parts[:-1]) if part in _ROLE_DIRS), None)
    file = _File(path, to_lines(text), _role(path, directory))
    try:
        documents = list(yaml.compose_all(text, Loader=yaml.CSafeLoader))
    except yaml.YAMLError, RecursionError:
        return []
    symbols = [symbol for node in documents for symbol in _document(file, node)]
    if file.role and directory == "tasks" and path.stem == "main":
        symbols.insert(0, Symbol("role", file.role, file.role, path, 1, len(file.lines) - 1))
    return symbols


def is_use(line: str, column: int) -> bool:
    """Tell whether a match in a YAML line is a use of a name rather than prose.

    Args:
        line: The line.
        column: Where the match starts.

    Returns:
        False in comment lines, and in the title of a task unless it has a template in it.
    """
    title = _TITLE.match(line)
    return not (line.lstrip().startswith("#") or (title and column >= title.end()))


def _role(path: Path, directory: str | None) -> str | None:
    """Name the role a file belongs to, if it is under ``roles/<name>/<directory>/``."""
    if directory is None:
        return None
    index = len(path.parts) - 1 - path.parts[::-1].index(directory)
    return path.parts[index - 1] if path.parts[index - 2] == "roles" else None


def _pairs(node: yaml.Node | None) -> list[tuple[str, yaml.Node, yaml.Node]]:
    if not isinstance(node, yaml.MappingNode):
        return []
    return [(str(key.value), key, value) for key, value in node.value]


def _items(node: yaml.Node | None) -> list[yaml.Node]:
    return node.value if isinstance(node, yaml.SequenceNode) else []


def _document(file: _File, node: yaml.Node) -> Iterator[Symbol]:
    keys = {key for item in _items(node)[:1] for key, _, _ in _pairs(item)}
    if keys.intersection(_PLAY_KEYS):
        for play in _items(node):
            yield from _play(file, play)
    elif keys:
        kind = "handler" if "handlers" in file.path.parts else "task"
        if "name" in keys or any(part in _TASK_DIRS for part in file.path.parts):
            yield from _tasks(file, node, kind, 0)
    elif any(part in _VARS_DIRS for part in file.path.parts):
        yield from _variables(file, node)
    else:
        for name, key, value in _pairs(node):
            yield file.symbol("key", name, key, value, _scalar(value))


def _scalar(node: yaml.Node) -> str:
    """Show a value if it is short enough to be worth it."""
    return one_line(node.value) if isinstance(node, yaml.ScalarNode) else ""


def _variables(file: _File, node: yaml.Node | None, depth: int = 0) -> Iterator[Symbol]:
    for name, key, value in _pairs(node):
        yield file.symbol("var", name, key, value, _scalar(value), depth)


def _play(file: _File, play: yaml.Node) -> Iterator[Symbol]:
    fields = {name: value for name, _, value in _pairs(play)}
    hosts = next((_scalar(fields[key]) for key in _PLAY_KEYS if key in fields), "")
    name = _scalar(fields["name"]) if "name" in fields else hosts
    yield file.symbol("play", name, play, play, f"hosts: {hosts}")
    yield from _variables(file, fields.get("vars"), 1)
    for key in _TASK_LISTS:
        kind = "handler" if key == "handlers" else "task"
        yield from _tasks(file, fields.get(key), kind, 1)


def _tasks(file: _File, node: yaml.Node | None, kind: str, depth: int) -> Iterator[Symbol]:
    for task in _items(node):
        fields = {name: value for name, _, value in _pairs(task)}
        is_block = "block" in fields
        module = next((key for key in fields if key not in _TASK_KEYWORDS), "")
        name = _scalar(fields["name"]) if "name" in fields else ""
        if name:
            shown_kind = "block" if is_block else kind
            signature = "" if is_block else module
            yield file.symbol(shown_kind, name, task, task, signature, depth)
        if "listen" in fields:
            for topic in _items(fields["listen"]) or [fields["listen"]]:
                yield file.symbol(kind, _scalar(topic), task, task, f"listen, {module}", depth)
        if "register" in fields:
            register = fields["register"]
            result = f"registered by {name or module}"
            yield file.symbol("var", _scalar(register), register, register, result, depth + 1)
        for key in ("vars", *_SET_FACT):
            for symbol in _variables(file, fields.get(key), depth + 1):
                if symbol.name != "cacheable":
                    yield symbol
        for key in ("block", "rescue", "always"):
            yield from _tasks(file, fields.get(key), kind, depth + 1)
