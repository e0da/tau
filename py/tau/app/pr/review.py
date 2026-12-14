"""`pr.review`: post a PR review strictly as the review App (#420)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass, field

from tau.adapters.gh_app import app_token
from tau.adapters.gh_pr_review import GhPrReviews
from tau.contracts.pr_review import ReviewPoster

AUTH_REQUIRED_EXIT = 6
VALID_EVENTS = frozenset({"APPROVE", "REQUEST_CHANGES", "COMMENT"})


@dataclass(frozen=True, slots=True)
class ReviewPorts:
    """What a PR review action touches; tests pass fakes."""

    reviews: ReviewPoster = field(default_factory=GhPrReviews)
    token: Callable[[], str | None] = app_token


def _no_token() -> int:
    print(
        "ERROR: pr.review_token_command is unset or printed no token; "
        "refusing to fall back to personal credentials.",
        file=sys.stderr,
    )
    return AUTH_REQUIRED_EXIT


def create(
    *,
    repo: str,
    pr_number: int,
    commit_id: str,
    event: str,
    body: str = "",
    ports: ReviewPorts | None = None,
) -> int:
    """Post a PR review on `commit_id` as the review App; fails loudly when token is missing."""
    if event not in VALID_EVENTS:
        raise ValueError(
            f"Unsupported review event {event!r}; expected one of {sorted(VALID_EVENTS)}"
        )
    ports = ports or ReviewPorts()
    secret = ports.token()
    if secret is None:
        return _no_token()
    return ports.reviews.create(
        repo,
        pr_number,
        token=secret,
        commit_id=commit_id,
        event=event,
        body=body,
    )
