"""The git port (TEP-0004): the repository this process works in, read and changed through git."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Commit:
    """One commit's message: its subject line, and the body after it without trailing newlines."""

    subject: str
    body: str


class Git(Protocol):
    def tags(self, pattern: str) -> tuple[str, ...]:
        """The tags matching a glob `pattern`, in name order."""
        ...

    def log(self, path: str, *, since: str | None) -> tuple[Commit, ...]:
        """The commits reachable from HEAD and not from `since`, newest first, that change
        `path`. `path` is from the repository's top; `.` is the whole repository."""
        ...
