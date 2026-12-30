"""Tests for finding definitions in Ansible (and other) YAML."""

from pathlib import Path

import pytest

from frugal_mcp.symbols.ansible import extract, is_use

type Row = tuple[str, str, int, int]


def rows(path: str, source: str) -> list[Row]:
    return [(s.kind, s.qualname, s.line, s.end) for s in extract(Path(path), source.encode())]


PLAYBOOK = """\
---
- name: Web
  hosts: web
  vars:
    port: 80
  pre_tasks:
    - ansible.builtin.set_fact:
        when_ready: true
        cacheable: true
  handlers:
    - name: Restart
      listen: web changed
      service: {name: x}
    - name: Reload
      listen:
        - one
        - two
      service:
        name: x
        # trailing comment


- import_playbook: other.yml
"""


def test_playbook() -> None:
    assert rows("/p/site.yml", PLAYBOOK) == [
        ("play", "Web", 2, 20 - 1),
        ("var", "port", 5, 5),
        ("var", "when_ready", 8, 8),
        ("handler", "Restart", 11, 13),
        ("handler", "web changed", 11, 13),
        ("handler", "Reload", 14, 19),
        ("handler", "one", 14, 19),
        ("handler", "two", 14, 19),
        ("play", "other.yml", 23, 23),
    ]


def test_role_tasks() -> None:
    source = """\
- name: Install
  package: {name: nginx}
  register: out
- block:
    - command: |
        long
        text
      vars:
        x: 1
  rescue:
    - name: Undo
      command: undo
- just a string
"""
    assert rows("/p/roles/nginx/tasks/main.yml", source) == [
        ("role", "nginx", 1, 13),
        ("task", "nginx : Install", 1, 3),
        ("var", "out", 3, 3),
        ("var", "x", 9, 9),
        ("task", "nginx : Undo", 11, 12),
    ]
    # Another file of the role does not define the role again.
    kinds = {row[0] for row in rows("/p/roles/nginx/tasks/more.yml", source)}
    assert "role" not in kinds


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/p/group_vars/all.yml", ("var", "port", 1, 1)),
        ("/p/roles/x/defaults/main.yml", ("var", "port", 1, 1)),
        ("/p/tasks/defaults/main.yml", ("var", "port", 1, 1)),
        ("/p/docker-compose.yml", ("key", "port", 1, 1)),
    ],
)
def test_mappings_are_read_by_where_they_are(path: str, expected: Row) -> None:
    assert rows(path, "port: 80\nhosts: [a, b]\n")[0] == expected


def test_vault_values_are_never_evaluated() -> None:
    source = "password: !vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  6162\nnext: 1\n"
    assert rows("/p/vars/main.yml", source) == [("var", "password", 1, 3), ("var", "next", 4, 4)]


@pytest.mark.parametrize(
    "source",
    ["a: [", "$ANSIBLE_VAULT;1.1;AES256\n3132\n", "", "- 1\n- 2\n", "- color: red\n", "[" * 5000],
)
def test_other_content_defines_nothing(source: str) -> None:
    assert rows("/p/x.yml", source) == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("  # port", False),
        ("- name: Open port", False),
        ("  name: Open port", False),
        ("- name: Open {{ port }}", True),
        ("  when: port", True),
    ],
)
def test_prose_is_not_a_use(line: str, expected: bool) -> None:
    assert is_use(line, line.index("port")) is expected
