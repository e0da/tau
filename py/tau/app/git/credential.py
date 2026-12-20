"""Application actions for `tau git credential {get,store,erase}` (#665)."""

from __future__ import annotations

from tau.contracts.broker import CredentialBrokerPort
from tau.domain.git_credential import format_git_credential, parse_git_credential_request

DEFAULT_PRINCIPAL = "principal.integrator_app"


def get(
    raw_stdin: str,
    *,
    broker: CredentialBrokerPort,
    principal: str = DEFAULT_PRINCIPAL,
) -> str:
    """Parse Git credential stdin, mint a short-lived token, and format stdout."""
    req = parse_git_credential_request(raw_stdin)
    minted = broker.mint_git_credential(principal=principal, repo=req.repo)
    return format_git_credential(minted.username, minted.password)


def store() -> None:
    """No-op: broker-minted credentials are ephemeral and never persisted to disk."""


def erase() -> None:
    """No-op: broker-minted credentials are ephemeral and never persisted to disk."""
