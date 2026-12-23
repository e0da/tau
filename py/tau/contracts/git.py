"""The git port (TEP-4): the repository this process works in, read and changed through git.

A revision is a commit id, a tag or `HEAD`, optionally followed by `~<n>` for its n-th parent.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Commit:
    """One commit's message: its subject line, and the body after it without trailing newlines."""

    subject: str
    body: str


@dataclass(frozen=True, slots=True)
class WorktreeState:
    """Observed git worktree state for clean detached checkout verification (#729)."""

    head_sha: str
    is_detached: bool
    is_dirty: bool
    untracked_files: tuple[str, ...] = ()
    branch: str | None = None


class GitError(Exception):
    """git refused: an unknown revision, or a fetch that failed."""


class Git(Protocol):
    def tags(self, pattern: str) -> tuple[str, ...]:
        """The tags matching a glob `pattern`, in name order."""
        ...

    def log(self, path: str, *, since: str | None) -> tuple[Commit, ...]:
        """The commits reachable from HEAD and not from `since`, newest first, that change
        `path`. `path` is from the repository's top; `.` is the whole repository."""
        ...

    def has_commit(self, revision: str) -> bool:
        """Whether `revision` names a commit this repository holds."""
        ...

    def fetch(self, revision: str) -> None:
        """Fetch the commit `revision` names from `origin`."""
        ...

    def merge_base(self, one: str, other: str) -> str:
        """The commit id of the best common ancestor of two revisions."""
        ...

    def patch_id(self, start: str, end: str) -> str:
        """An id for the change from `start` to `end`: equal ids are the same change, whitespace
        included. Empty when nothing changes."""
        ...

    def commit_files(self, revision: str) -> tuple[str, ...]:
        """The repository-relative file paths modified by `revision`."""
        ...

    def worktree_state(self, path: Path | None = None) -> WorktreeState:
        """Inspect HEAD SHA, detached state, dirty flag, and untracked files of a worktree."""
        ...


@dataclass(frozen=True, slots=True)
class WorktreeInfo:
    """One git worktree observed under a repository."""

    path: str
    repo: str
    branch: str | None
    clean: bool
    unpushed_count: int


@dataclass(frozen=True, slots=True)
class BranchInfo:
    """One local git branch observed in a repository."""

    repo: str
    branch: str
    unpushed_count: int


class GitWorkspace(Protocol):
    """Port for inspecting and managing agent clones, worktrees, and branches (TEP-346)."""

    def list_clones(self, root: str) -> tuple[str, ...]:
        """Return repository clone paths directly under `root`."""
        ...

    def list_worktrees(self, repo: str) -> tuple[WorktreeInfo, ...]:
        """Return all worktrees attached to `repo`."""
        ...

    def list_branches(self, repo: str) -> tuple[BranchInfo, ...]:
        """Return all local branches in `repo` with their unpushed commit counts."""
        ...

    def add_worktree(self, repo: str, path: str, branch: str, base: str = "origin/main") -> None:
        """Create a new worktree at `path` on a new `branch` off `base`."""
        ...

    def remove_worktree(self, repo: str, path: str) -> None:
        """Remove a clean worktree at `path`."""
        ...

    def delete_branch(self, repo: str, branch: str) -> None:
        """Delete a local branch in `repo`."""
        ...
