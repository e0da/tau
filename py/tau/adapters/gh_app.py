"""GitHub App installation tokens via control-plane broker."""

from __future__ import annotations

import sys

from tau.adapters.broker_http import BrokerHttpError, HttpCredentialBroker
from tau.adapters.config import config, journal_token, journal_url


def _broker_settings() -> tuple[str, str]:
    url = str(config.get("broker.url") or "").strip() or (journal_url() or "").strip()
    bearer = str(config.get("broker.bearer_token") or "").strip() or (journal_token() or "").strip()
    return url, bearer


def broker_token(
    principal: str,
    repo: str,
    *,
    bearer_token: str | None = None,
) -> str | None:
    """Mint a short-lived GitHub App token from the broker, or None if unconfigured."""
    url, default_bearer = _broker_settings()
    if not url or not repo.strip():
        return None
    bearer = (bearer_token or "").strip() or default_bearer
    broker = HttpCredentialBroker(base_url=url, bearer_token=bearer)
    minted = broker.mint_git_credential(principal=principal, repo=repo)
    return minted.token.strip() or None


def review_token(repo: str | None = None) -> str | None:
    """Return a broker-minted review App token, or None when unconfigured or denied."""
    url, _ = _broker_settings()
    if not url:
        return None
    if not repo or not repo.strip():
        print("ERROR: broker is configured but repository slug is missing.", file=sys.stderr)
        return None
    principal = str(config.get("pr.review_principal") or "principal.review_app").strip()
    review_bearer = (
        str(config.get("broker.review_bearer_token") or "").strip()
        or str(config.get("broker.bearer_token") or "").strip()
        or None
    )
    try:
        return broker_token(principal, repo, bearer_token=review_bearer)
    except BrokerHttpError as err:
        print(f"ERROR: broker denied or failed review token request: {err}", file=sys.stderr)
        return None
