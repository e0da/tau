"""`pr.context`: fetch and render a pull request's whole review state, unfiltered."""

from __future__ import annotations

from collections.abc import Sequence

from tau.contracts.pr import PRCheck, PRPayload, ReviewContext
from tau.domain.pr_context import parse_repo
from tau.domain.pr_context import render as render_context


def get(repo: str, pr_number: int, *, review_context: ReviewContext) -> str:
    """Fetch a PR's GraphQL review state and unpassed checks, then render them unfiltered."""
    parse_repo(repo)
    if pr_number <= 0:
        raise ValueError(f"PR number must be positive, got {pr_number}")
    payload = review_context.pr_context_graphql(repo, pr_number)
    checks = review_context.pr_checks(repo, pr_number)
    return render_context(payload, checks)


def render(payload: PRPayload, checks: Sequence[PRCheck] | None = None) -> str:
    """Render a saved GraphQL PR context payload without calling GitHub."""
    return render_context(payload, checks)
