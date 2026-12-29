"""GitHub App installation tokens via control-plane broker."""

from __future__ import annotations

from tau.adapters.broker_http import BrokerHttpError, HttpCredentialBroker
from tau.adapters.config import config


def _broker_settings() -> tuple[str, str]:
    url = str(config.get("broker.url") or "").strip()
    bearer = str(config.get("broker.bearer_token") or "").strip()
    return url, bearer


def broker_token(
    principal: str,
    repo: str,
    *,
    capability: str,
    bearer_token: str | None = None,
) -> str | None:
    """Mint a short-lived GitHub App token from the broker, or None if unconfigured."""
    url, default_bearer = _broker_settings()
    if not url or not repo.strip():
        return None
    bearer = bearer_token.strip() if bearer_token is not None else default_bearer
    broker = HttpCredentialBroker(base_url=url, bearer_token=bearer)
    minted = broker.mint_git_credential(principal=principal, repo=repo, capability=capability)
    return minted.token.strip() or None


def review_token(repo: str | None = None) -> str | None:
    """Return a broker-minted review App token, or None when broker.url is unset."""
    url, _ = _broker_settings()
    if not url:
        return None
    if not repo or not repo.strip():
        raise BrokerHttpError("broker is configured but repository slug is missing")
    principal = str(config.get("pr.review_principal") or "").strip()
    if not principal:
        raise ValueError(
            "pr.review_principal must not be empty "
            "(set TAU_PR_REVIEW_PRINCIPAL or pr.review_principal)"
        )
    review_bearer = str(config.get("broker.review_bearer_token") or "").strip()
    if not review_bearer:
        raise BrokerHttpError(
            "review broker bearer token is not configured "
            "(set TAU_BROKER_REVIEW_BEARER_TOKEN or broker.review_bearer_token)"
        )
    return broker_token(
        principal,
        repo,
        capability="post_review_check",
        bearer_token=review_bearer,
    )
