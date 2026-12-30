"""Tests for keeping credentials out of prompts."""

from pathlib import Path

import pytest

from frugal_mcp.assist.secrets import holds_secrets, redact


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.production",
        "id_ed25519",
        "server.key",
        "tls.PEM",
        "terraform.tfstate",
        "terraform.tfstate.backup",
        ".vault_pass",
        "vault-password.txt",
        "credentials",
        "kubeconfig",
    ],
)
def test_files_that_hold_secrets(name: str) -> None:
    assert holds_secrets(Path("/p") / name)


@pytest.mark.parametrize("name", [".env.example", "main.tf", "keys.py", "vault.yml", "id_rsa.pub"])
def test_files_that_do_not(name: str) -> None:
    assert not holds_secrets(Path("/p") / name)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("key = AKIA" + "A" * 16, "key = [redacted]"),
        ("ghp_" + "a" * 36 + " x", "[redacted] x"),
        ('db_password = "hunter22"', 'db_password = "[redacted]"'),
        ("{'api-key': 'abcdefgh'}", "{'api-key': '[redacted]'}"),
        ("mysql_root_password: s3cretpw", "mysql_root_password: [redacted]"),
        ("- secret=abc123xyz ", "- secret=[redacted]"),
    ],
)
def test_credentials_are_removed(text: str, expected: str) -> None:
    assert redact(text) == (expected, 1)


@pytest.mark.parametrize(
    "text",
    [
        "password: SecretStr",
        'password = "{{ vault_password }}"',
        "password = var.db_password2",
        'password = "${random_password.db.result}"',
        "password = get_password(1)",
        "the password is long",
    ],
)
def test_code_about_credentials_is_kept(text: str) -> None:
    assert redact(text)[0] == text


def test_line_numbers_do_not_change() -> None:
    key = "-----BEGIN RSA PRIVATE KEY-----\nabc\ndef\n-----END RSA PRIVATE KEY-----"
    vault = "x: !vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  6162\n  6364"
    text, count = redact(f"{key}\nmiddle\n{vault}\nend")
    assert count == 2
    assert text.splitlines()[4] == "middle"
    assert text.splitlines()[9] == "end"
    assert "abc" not in text
    assert "6162" not in text
