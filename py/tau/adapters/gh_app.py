"""GitHub App installation tokens via control-plane broker or `pr.review_token_command`."""

from __future__ import annotations

import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tau.adapters.broker_http import BrokerHttpError, HttpCredentialBroker
from tau.adapters.config import config, journal_token, journal_url


def _broker_settings() -> tuple[str, str]:
    url = str(config.get("broker.url") or "").strip() or (journal_url() or "").strip()
    bearer = str(config.get("broker.bearer_token") or "").strip() or (journal_token() or "").strip()
    return url, bearer


def app_token(run: Callable[..., Any] = subprocess.run) -> str | None:
    """Run the configured token command; None when it is unset or prints nothing."""
    argv = shlex.split(str(config.get("pr.review_token_command") or ""))
    if not argv:
        return None
    if argv[0].startswith("~"):
        argv[0] = str(Path(argv[0]).expanduser())
    out = str(run(argv, text=True, capture_output=True, check=True).stdout).strip()
    return out or None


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


def review_token(
    repo: str | None = None,
    *,
    run: Callable[..., Any] = subprocess.run,
) -> str | None:
    """Return a review App token (broker when configured, else `app_token()`; never personal)."""
    url, _ = _broker_settings()
    if url:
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
    return app_token(run=run)
