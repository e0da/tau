"""The git port (TEP-0004): the repository this process works in, read and changed through git.

A revision is a commit id, a tag or `HEAD`, optionally followed by `~<n>` for its n-th parent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Commit:
    """One commit's message: its subject line, and the body after it without trailing newlines."""

    subject: str
    body: str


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
