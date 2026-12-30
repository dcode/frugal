"""Reads the configuration file and finds the API key of the assist models."""

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

import keyring
import keyring.errors
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError

from frugal_mcp.errors import ConfigError

KEYRING_SERVICE = "frugal-mcp"
CONFIG_ENV = "FRUGAL_MCP_CONFIG"


class _Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ModelSettings(_Settings):
    """One assist model.

    Attributes:
        name: The model's name in the API.
        context_tokens: Size of its context window.
        vision: Whether it accepts images.
        extra_body: Extra fields for the request, such as a setting that turns reasoning off.
    """

    name: str
    context_tokens: Annotated[int, Field(ge=4_000)] = 32_000
    vision: bool = False
    extra_body: dict[str, Any] = {}


class AssistSettings(_Settings):
    """The assist models: free or cheap ones that read text so that the agent does not have to.

    Attributes:
        base_url: Root of an OpenAI-compatible API, normally ending in ``/v1``.
        api_key_env: Environment variable to read the API key from.
        concurrency: Most requests to run at once.
        timeout_seconds: Most time to spend on one question. Goose gives up on a tool after
            300 seconds.
        models: Tried in order; the next one is used when one fails.
    """

    base_url: AnyHttpUrl
    api_key_env: str = "FRUGAL_MCP_API_KEY"
    concurrency: Annotated[int, Field(ge=1, le=64)] = 4
    timeout_seconds: Annotated[float, Field(gt=0)] = 270
    models: Annotated[tuple[ModelSettings, ...], Field(min_length=1)]

    @property
    def keyring_user(self) -> str:
        """The name the API key is stored under in the system keychain."""
        return urlsplit(str(self.base_url)).netloc


class Config(_Settings):
    """The whole configuration file.

    Attributes:
        assist: The assist models; without them there is no ``ask`` tool.
    """

    assist: AssistSettings | None = None


def config_path(environ: Mapping[str, str] = os.environ) -> Path:
    """Work out where the configuration file is.

    Args:
        environ: The process environment.

    Returns:
        ``FRUGAL_MCP_CONFIG`` if set, else ``frugal-mcp/config.toml`` in the user's config
        directory.
    """
    if chosen := environ.get(CONFIG_ENV):
        return Path(chosen).expanduser()
    base = environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "frugal-mcp" / "config.toml"


def load_config(path: Path) -> Config:
    """Read the configuration file.

    Args:
        path: Where it is.

    Returns:
        The settings; the defaults if there is no file.

    Raises:
        ConfigError: The file cannot be read or its content is not valid.
    """
    try:
        return Config.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{path}: {_explain(exc)}") from exc


def _explain(exc: Exception) -> str:
    if not isinstance(exc, ValidationError):
        return str(exc)
    # Leave out the rejected values; somebody may have put the API key in the wrong place.
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


def find_api_key(settings: AssistSettings, environ: Mapping[str, str] = os.environ) -> str | None:
    """Look up the API key: in the environment first, then in the system keychain.

    Args:
        settings: Says which variable and which keychain entry.
        environ: The process environment.

    Returns:
        The key, or None if there is none, as is normal for a model server on this machine.
    """
    if key := environ.get(settings.api_key_env):
        return key
    try:
        return keyring.get_password(KEYRING_SERVICE, settings.keyring_user)
    except keyring.errors.KeyringError:
        return None


def store_api_key(settings: AssistSettings, key: str) -> None:
    """Save the API key in the system keychain.

    Args:
        settings: Says which keychain entry.
        key: The API key.

    Raises:
        ConfigError: This system has no usable keychain.
    """
    try:
        keyring.set_password(KEYRING_SERVICE, settings.keyring_user, key)
    except keyring.errors.KeyringError as exc:
        raise ConfigError(
            f"No usable keychain on this system; set {settings.api_key_env} instead."
        ) from exc
