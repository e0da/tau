"""Outbound port and payload types for GitHub PR operations (ADR-0003)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

PRPayload = dict[str, object]


@dataclass(frozen=True)
class Review:
    """One review as submitted; `state` stays the submitted verdict after GitHub dismisses it."""

    id: int
    url: str
    login: str
    state: str
    commit: str
    submitted_at: str
    dismissed_by_push: bool


class GhPort(Protocol):
    """Port for the GitHub CLI calls the PR ready and merge actions make."""

    def view_pr(self, pr_number: int) -> PRPayload: ...
    def stack_prs(self, pr_number: int) -> list[int]: ...
    def reviews(self, pr_number: int) -> list[Review]: ...
    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int: ...
    def mark_ready(self, pr_number: int) -> int: ...
    def merge_pr(self, pr_number: int, *, head_sha: str) -> int: ...


class PatchPort(Protocol):
    """Port for comparing a PR's own change at a reviewed commit with its change at head."""

    def same_change(self, *, base: str, head: str, reviewed: str, commits: int) -> bool: ...
    def change_ids(
        self, *, base: str, head: str, reviewed: str, commits: int
    ) -> tuple[str, str]: ...
