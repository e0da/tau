"""Outbound port and payload types for GitHub PR operations (ADR-0003)."""

from __future__ import annotations

from typing import Protocol

PRPayload = dict[str, object]


class GhPort(Protocol):
    """Port for GitHub CLI operations used by guarded PR ready and merge gates."""

    def view_pr(self, pr_number: int) -> PRPayload: ...
    def checks_green(self, pr_number: int) -> bool: ...
    def unresolved_threads(self, pr_number: int) -> int: ...
    def open_code_scanning_alerts(self, pr_number: int) -> int: ...
    def stack_prs(self, pr_number: int) -> list[int]: ...
    def mark_ready(self, pr_number: int) -> int: ...
    def mark_draft(self, pr_number: int) -> int: ...
    def merge_pr(self, pr_number: int, *, head_sha: str) -> int: ...


class ChangeDiffPort(Protocol):
    """Port for the git diffs that decide whether a review receipt survives a rebase (S-106)."""

    def change_diff(self, base_sha: str, head_sha: str) -> tuple[bytes, int]:
        """Diff from merge-base(base, head) to head, and the commit count in that range."""
        ...

    def reviewed_diff(self, reviewed_sha: str, commits: int) -> bytes:
        """Diff of the last `commits` commits ending at `reviewed_sha`."""
        ...

    def boundary_in_base(self, reviewed_sha: str, commits: int, base_sha: str) -> bool:
        """True when `reviewed_sha~commits` is in `base_sha`'s history, patch-equivalent there,
        or has the same tree as a first-parent commit of the base (a squash merge)."""
        ...
