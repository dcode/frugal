"""Tests for the configuration file and the API key."""

from pathlib import Path

import keyring.errors
import pytest

from frugal_mcp.config import (
    AssistSettings,
    Config,
    config_path,
    find_api_key,
    load_config,
    store_api_key,
)
from frugal_mcp.errors import ConfigError

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"


def test_where_the_file_is() -> None:
    assert config_path({"FRUGAL_MCP_CONFIG": "/etc/f.toml"}) == Path("/etc/f.toml")
    assert config_path({"XDG_CONFIG_HOME": "/c"}) == Path("/c/frugal-mcp/config.toml")
    assert config_path({}) == Path.home() / ".config" / "frugal-mcp" / "config.toml"


def test_no_file_means_defaults(tmp_path: Path) -> None:
    assert load_config(tmp_path / "none.toml") == Config()


def test_the_example_is_valid() -> None:
    assist = load_config(EXAMPLE).assist
    assert assist is not None
    assert [model.name for model in assist.models] == ["free-model-large", "free-model-small"]
    assert assist.keyring_user == "llm.example.com"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not toml", "Expected '='"),
        ("[assist]\nbase_url = 'https://x.example.com'\nmodels = []\n", "assist.models: "),
        ("[assist]\nmodels = [{name = 'm'}]\nbase_url = 'x'\n", "assist.base_url: "),
        ("[assist]\nbase_url = 'https://x.example.com'\n", "assist.models: Field required"),
    ],
)
def test_mistakes_are_explained(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(content, encoding="utf-8", newline="\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert str(caught.value).startswith(f"{path}: ")
    assert message in str(caught.value)


def test_a_key_in_the_wrong_place_is_not_repeated(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("api_key = 'sk-very-secret'\n", encoding="utf-8", newline="\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert "sk-very-secret" not in str(caught.value)


def test_key_comes_from_the_environment_then_the_keychain(
    settings: AssistSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("keyring.get_password", lambda service, user: f"{service}/{user}")
    assert find_api_key(settings, {"FRUGAL_MCP_API_KEY": "k"}) == "k"
    assert find_api_key(settings, {}) == "frugal-mcp/llm.example.com"


def _no_keychain(*_: str) -> None:
    raise keyring.errors.NoKeyringError


def test_systems_without_a_keychain(
    settings: AssistSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("keyring.get_password", _no_keychain)
    monkeypatch.setattr("keyring.set_password", _no_keychain)
    assert find_api_key(settings, {}) is None
    with pytest.raises(ConfigError, match="set FRUGAL_MCP_API_KEY instead"):
        store_api_key(settings, "k")
