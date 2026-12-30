import re

import pytest

import frugal_mcp
from frugal_mcp.errors import ConfigError, FrugalMcpError


def test_version_is_semver() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", frugal_mcp.__version__)


def test_errors_share_one_base() -> None:
    with pytest.raises(FrugalMcpError, match="bad setting"):
        raise ConfigError("bad setting")
