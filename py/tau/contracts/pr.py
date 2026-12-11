"""Outbound port and payload types for GitHub PR operations (ADR-0003)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

PRPayload = dict[str, object]


@dataclass(frozen=True, slots=True)
class PRRef:
    """An open pull request's number and the branches it joins."""

    number: int
    base: str
    head: str


@dataclass(frozen=True, slots=True)
class Comment:
    """One conversation comment on a pull request."""

    id: int
    body: str


class Forge(Protocol):
    """Port for the GitHub CLI calls the PR ready and merge actions make."""

    def view_pr(self, pr_number: int) -> PRPayload: ...
    def stack_prs(self, pr_number: int) -> list[int]: ...
    def mark_ready(self, pr_number: int) -> int: ...
    def merge_pr(self, pr_number: int, *, head_sha: str) -> int: ...


class Thread(Protocol):
    """Port for a pull request's conversation comments."""

    def comments(self, pr_number: int) -> list[Comment]: ...
    def add_comment(self, pr_number: int, body: str) -> None: ...
    def edit_comment(self, comment_id: int, body: str) -> None: ...


class Pulls(Protocol):
    """Port for the repository's open pull requests and each one's state."""

    def open_prs(self) -> list[PRRef]: ...
    def view_pr(self, pr_number: int) -> PRPayload: ...
