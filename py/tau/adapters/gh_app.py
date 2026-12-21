"""GitHub App installation tokens via control-plane broker or `pr.review_token_command`."""

from __future__ import annotations

import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tau.adapters.broker_http import BrokerHttpError, HttpCredentialBroker
from tau.adapters.config import config


def app_token(run: Callable[..., Any] = subprocess.run) -> str | None:
    """Run the configured token command; None when it is unset or prints nothing."""
    argv = shlex.split(str(config.get("pr.review_token_command") or ""))
    if not argv:
        return None
    if argv[0].startswith("~"):
        argv[0] = str(Path(argv[0]).expanduser())
    out = str(run(argv, text=True, capture_output=True, check=True).stdout).strip()
    return out or None


def broker_token(principal: str, repo: str) -> str | None:
    """Mint a short-lived GitHub App token from the broker, or None if unconfigured."""
    url = str(config.get("broker.url") or "").strip()
    bearer = str(config.get("broker.bearer_token") or "").strip()
    if not url or not bearer or not repo.strip():
        return None
    broker = HttpCredentialBroker(base_url=url, bearer_token=bearer)
    try:
        minted = broker.mint_git_credential(principal=principal, repo=repo)
    except BrokerHttpError:
        return None
    return minted.token.strip() or None


def review_token(
    repo: str | None = None,
    *,
    run: Callable[..., Any] = subprocess.run,
) -> str | None:
    """Return a review App token (broker first, else `app_token()`; never personal)."""
    if repo:
        principal = str(config.get("pr.review_principal") or "principal.review_app").strip()
        minted = broker_token(principal, repo)
        if minted:
            return minted
    return app_token(run=run)
