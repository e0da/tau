"""A repository held as a list of commits on one line of history, oldest first (TEP-0004)."""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase

from tau.contracts.git import Commit


@dataclass(frozen=True, slots=True)
class Committed:
    """One commit in a fake history: its message, the paths it changes and its tags."""

    subject: str
    body: str = ""
    paths: tuple[str, ...] = ("README.md",)
    tags: tuple[str, ...] = ()


def _changes(commit: Committed, path: str) -> bool:
    return path == "." or any(p == path or p.startswith(f"{path}/") for p in commit.paths)


@dataclass(frozen=True)
class FakeGit:
    history: tuple[Committed, ...]

    def tags(self, pattern: str) -> tuple[str, ...]:
        names = (tag for commit in self.history for tag in commit.tags)
        return tuple(sorted(name for name in names if fnmatchcase(name, pattern)))

    def log(self, path: str, *, since: str | None) -> tuple[Commit, ...]:
        start = 0
        if since is not None:
            start = next(i for i, c in enumerate(self.history) if since in c.tags) + 1
        return tuple(
            Commit(c.subject, c.body) for c in reversed(self.history[start:]) if _changes(c, path)
        )
