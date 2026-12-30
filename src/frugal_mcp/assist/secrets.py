"""Keeps credentials out of what is sent to assist models."""

import re
from pathlib import Path

# Files that exist to hold secrets. Terraform state stores passwords in plain text.
_SECRET_FILES = re.compile(
    r"^\.env(?:\..+)?$|^\.(?:netrc|pgpass|npmrc|pypirc|git-credentials|vault[-_]pass.*)$"
    r"|^(?:vault[-_]pass(?:word)?(?:\..+)?|credentials(?:\.json)?|kubeconfig|htpasswd)$"
    r"|^id_(?:rsa|dsa|ecdsa|ed25519)$|\.(?:pem|key|p12|pfx|jks|keystore|kdbx|tfstate)$"
    r"|\.tfstate\.backup$",
    re.IGNORECASE,
)
_SAFE_FILES = re.compile(r"\.(?:example|sample|template|dist)$", re.IGNORECASE)

# Tokens that can be recognized for certain, and values assigned to telling names.
_TOKENS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\$ANSIBLE_VAULT;[^\n]*(?:\n[ \t]*[0-9a-f]+(?=\s|\Z))*"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_\w{40,}\b|\bglpat-[\w-]{20,}"
    r"|\bxox[abprs]-[\w-]{10,}|\bsk-[\w-]{20,}|\bAIza[\w-]{35}\b"
    r"|\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]+",
    re.DOTALL,
)
_NAME = (
    r"[\w.-]*(?:passw(?:or)?d|secret|api[_-]?key|access[_-]?key|auth[_-]?token|private[_-]?key)[\w-]*"
    r"['\"]?[ \t]*[:=][ \t]*"
)
_QUOTED = re.compile(rf"({_NAME})(['\"])[^'\"{{}}$\s]{{6,}}\2", re.IGNORECASE)
# Without quotes, as in YAML and INI files, only a value with a digit is taken for a password;
# ``password: SecretStr`` is a type. Dotted names are references, as in ``var.password2``.
_UNQUOTED = re.compile(
    rf"^([ \t-]*{_NAME})(?![a-z_]\w*\.[\w.]+\s*$)(?=[^\s'\"]*\d)[^\s'\"{{}}$()\[\]]{{6,}}[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)

REDACTED = "[redacted]"


def holds_secrets(path: Path) -> bool:
    """Tell from its name whether a file exists to hold secrets.

    Args:
        path: The file.

    Returns:
        True for private keys, ``.env`` files, Terraform state and the like, but not for
        examples of them.
    """
    return bool(_SECRET_FILES.search(path.name)) and not _SAFE_FILES.search(path.name)


def redact(text: str) -> tuple[str, int]:
    """Remove credentials from some text, keeping its line numbers.

    Recognizes well-known token formats, private keys, Ansible Vault blocks, and literal
    values assigned to names such as ``db_password``. It cannot recognize everything.

    Args:
        text: Any text.

    Returns:
        The text without them, and how many were removed.
    """
    text, tokens = _TOKENS.subn(lambda m: REDACTED + "\n" * m[0].count("\n"), text)
    text, quoted = _QUOTED.subn(rf"\1\2{REDACTED}\2", text)
    text, unquoted = _UNQUOTED.subn(rf"\1{REDACTED}", text)
    return text, tokens + quoted + unquoted
