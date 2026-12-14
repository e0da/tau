"""Contract for posting pull request reviews as the review App (#420)."""

from __future__ import annotations

from typing import Protocol


class ReviewPoster(Protocol):
    """Port that posts a PR review authenticated with a review App installation token."""

    def create(
        self,
        repo: str,
        pr_number: int,
        *,
        token: str,
        commit_id: str,
        event: str,
        body: str,
    ) -> int: ...
