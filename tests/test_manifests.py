"""Tests that the plugin manifests are valid, and agree with each other and the package.

Each agent host reads its own file, so nothing else would notice a mistake in one of them.
"""

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from frugal_mcp import __version__

ROOT = Path(__file__).parent.parent
SCHEMAS = Path(__file__).parent / "schemas"


def read(name: str) -> dict[str, Any]:
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["plugin", "mcp"])
def test_agent_plugins_format(name: str) -> None:
    manifest = read(f"{name}.json")
    schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(manifest, schema)
    assert manifest["$schema"] == schema["$id"]


@pytest.mark.parametrize(
    "name", ["plugin.json", ".goose-plugin/plugin.json", ".claude-plugin/plugin.json"]
)
def test_plugin_descriptions_agree(name: str) -> None:
    manifest, reference = read(name), read("plugin.json")
    assert manifest["version"] == __version__
    for key in ("name", "description", "repository", "license"):
        assert manifest[key] == reference[key]


@pytest.mark.parametrize(
    ("name", "root"),
    [
        ("mcp.json", "${PLUGIN_ROOT}"),
        (".goose-plugin/plugin.json", "${PLUGIN_ROOT}"),
        (".claude-plugin/plugin.json", "${CLAUDE_PLUGIN_ROOT}"),
    ],
)
def test_every_host_starts_the_same_server(name: str, root: str) -> None:
    servers = read(name)["mcpServers"]
    assert list(servers) == ["tools"]
    assert servers["tools"]["command"] == "uv"
    assert servers["tools"]["args"] == [
        *("run", "--quiet", "--frozen", "--no-dev"),
        *("--project", root, "frugal-mcp", "serve"),
    ]


def test_goose_gets_no_placeholder_it_does_not_know() -> None:
    # Goose replaces ${PLUGIN_ROOT} only; anything else would reach the server as it is.
    text = (ROOT / ".goose-plugin" / "plugin.json").read_text()
    assert text.count("${") == text.count("${PLUGIN_ROOT}")
