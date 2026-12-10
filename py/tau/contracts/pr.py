"""Outbound port and payload types for GitHub PR operations (ADR-0003)."""

from __future__ import annotations

from typing import Protocol

PRPayload = dict[str, object]


class GhPort(Protocol):
    """Port for the GitHub CLI calls the PR ready and merge actions make."""

    def view_pr(self, pr_number: int) -> PRPayload: ...
    def stack_prs(self, pr_number: int) -> list[int]: ...
    def mark_ready(self, pr_number: int) -> int: ...
    def merge_pr(self, pr_number: int, *, head_sha: str) -> int: ...


class PatchPort(Protocol):
    """Port for comparing a PR's own change at a reviewed commit with its change at head."""

    def same_change(self, *, base: str, head: str, reviewed: str, commits: int) -> bool: ...
