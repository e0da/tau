"""Port for content-addressed scoped gate execution, blob inspection, and cache persistence."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class GateRunner(Protocol):
    """Runtime boundary for git blobs, pass cache, and check execution."""

    def worktree_blobs(self) -> dict[str, str]:
        """Return repo-relative path -> `mode:oid` token for working-tree files."""
        ...

    def staged_blobs(self) -> dict[str, str]:
        """Return repo-relative path -> `mode:oid` token for the staged git index."""
        ...

    def head_blobs(self) -> dict[str, str]:
        """Return repo-relative path -> `mode:oid` token for HEAD, or empty on unborn branch."""
        ...

    def cache_has_passed(self, key: str) -> bool:
        """Return True when `key` has already been recorded as passed."""
        ...

    def cache_mark_passed(self, key: str) -> None:
        """Persist `key` as passed in the shared content-addressed cache."""
        ...

    def run_check(self, argv: Sequence[str], *, cwd_rel: str = ".") -> int:
        """Run one check command with GIT_* variables stripped; return its exit status."""
        ...
