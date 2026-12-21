"""Pure parser and formatter for the Git credential helper protocol (#665)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_REPO_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_CONTROL_CHARS_RE = re.compile(r"[\r\n\x00]")
_REPO_PATH_PARTS = 2


class GitCredentialError(ValueError):
    """Raised when a Git credential helper request or response fails validation."""


@dataclass(frozen=True)
class GitCredentialRequest:
    protocol: str
    host: str
    repo: str


def _parse_credential_fields(raw: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for raw_line in raw.split("\n"):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        if line == "":
            break
        if "\x00" in line or "=" not in line:
            raise GitCredentialError("malformed credential line")
        key, value = line.split("=", 1)
        if not key:
            raise GitCredentialError(f"invalid credential key: {key!r}")
        if key.endswith("[]"):
            continue
        if key in fields:
            raise GitCredentialError(f"duplicate credential key: {key!r}")
        fields[key] = value
    return fields


def parse_git_credential_request(raw: str) -> GitCredentialRequest:
    """Parse Git credential helper stdin into a validated GitHub HTTPS request.

    Fail-closed: only accepts ``protocol=https``, ``host=github.com``, and a
    clean ``owner/repo`` (optional ``.git`` suffix) path with no traversal or
    control-character injection.
    """
    fields = _parse_credential_fields(raw)

    protocol = fields.get("protocol", "")
    host = fields.get("host", "")
    path = fields.get("path", "")

    if protocol != "https":
        raise GitCredentialError(f"unsupported protocol: {protocol!r}")
    if host != "github.com":
        raise GitCredentialError(f"unsupported host: {host!r}")

    repo = _normalize_repo_path(path)
    return GitCredentialRequest(protocol=protocol, host=host, repo=repo)


def _normalize_repo_path(path: str) -> str:
    cleaned = path.strip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    parts = cleaned.split("/")
    if len(parts) != _REPO_PATH_PARTS:
        raise GitCredentialError(f"invalid repository path: {path!r}")
    owner, name = parts
    if (
        owner in {".", ".."}
        or name in {".", ".."}
        or not _REPO_SEGMENT_RE.match(owner)
        or not _REPO_SEGMENT_RE.match(name)
    ):
        raise GitCredentialError(f"invalid repository path: {path!r}")
    return f"{owner}/{name}"


def format_git_credential(username: str, token: str) -> str:
    """Format a Git credential helper stdout payload, rejecting control characters."""
    if not username or not token:
        raise GitCredentialError("username and token must be non-empty")
    if _CONTROL_CHARS_RE.search(username) or _CONTROL_CHARS_RE.search(token):
        raise GitCredentialError("credential fields must not contain control characters")
    return f"username={username}\npassword={token}\n"
