"""Application actions for `tau git credential` (#665)."""

from __future__ import annotations

from typing import TextIO

from tau.contracts.broker import CredentialBrokerPort
from tau.domain.git_credential import format_git_credential, parse_git_credential_request

DEFAULT_PRINCIPAL = "principal.integrator_app"


def get(
    raw_stdin: str,
    *,
    broker: CredentialBrokerPort,
    principal: str = DEFAULT_PRINCIPAL,
    out_stream: TextIO | None = None,
) -> str:
    """Parse Git credential stdin, mint a short-lived token, and emit protocol lines."""
    req = parse_git_credential_request(raw_stdin)
    minted = broker.mint_git_credential(
        principal=principal, repo=req.repo, capability="push_branch"
    )
    wire = format_git_credential(minted.username, minted.token)
    if out_stream is not None:
        out_stream.write(wire)
    return wire


def run(
    operation: str,
    raw_stdin: str,
    *,
    broker: CredentialBrokerPort,
    principal: str = DEFAULT_PRINCIPAL,
    out_stream: TextIO | None = None,
) -> str | None:
    """Execute a Git credential helper operation (`get`, `store`, or `erase`)."""
    if operation in {"store", "erase"}:
        return None
    if operation != "get":
        raise ValueError(f"unsupported credential operation: {operation!r}")
    return get(raw_stdin, broker=broker, principal=principal, out_stream=out_stream)
