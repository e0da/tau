"""A repository held as a list of commits, oldest first, with HEAD at the last (TEP-4).

Each commit follows the one before it, or the commit tagged `on`, so a history can branch and a
change can be replayed onto a moved base. Its id is its position, as 40 hex digits. A commit whose
tag is in `unfetched` is held only by `origin` until it is fetched by id, and as with git, fetching
it brings the commit but never its tag. A patch id compares whole files, so it is stricter than
git's, which compares only the changed hunks.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from tau.contracts.git import Commit, GitError, WorktreeState


@dataclass(frozen=True, slots=True)
class Committed:
    """One commit in a fake history: its message, the files it writes, its tags and its parent.

    `files` maps a path to its new contents; `None` writes the subject to `README.md`.
    """

    subject: str
    body: str = ""
    files: Mapping[str, str] | None = None
    tags: tuple[str, ...] = ()
    on: str | None = None

    @property
    def writes(self) -> Mapping[str, str]:
        return {"README.md": f"{self.subject}\n"} if self.files is None else self.files


@dataclass(frozen=True)
class FakeGit:
    history: tuple[Committed, ...]
    unfetched: frozenset[str] = frozenset()
    _fetched: set[int] = field(default_factory=set[int], init=False, repr=False, compare=False)

    def _tagged(self, name: str) -> int:
        found = [i for i, c in enumerate(self.history) if name in c.tags]
        if not found:
            raise GitError(f"unknown revision {name}")
        return found[0]

    def _parent(self, index: int) -> int | None:
        on = self.history[index].on
        return self._tagged(on) if on is not None else (index - 1 if index else None)

    def _resolve(self, revision: str) -> int:
        name = revision.partition("~")[0]
        start = self._find(name)
        origin_only = start not in self._fetched and self.unfetched & set(self.history[start].tags)
        if origin_only or name in self.unfetched:
            raise GitError(f"unknown revision {revision}")
        return self._find(revision)

    def _find(self, revision: str) -> int:
        """The commit `revision` names, whether or not it has been fetched."""
        name, _, back = revision.partition("~")
        ids = {f"{i:040x}": i for i in range(len(self.history))}
        if name == "HEAD":
            at = len(self.history) - 1 if self.history else None
        else:
            at = ids[name] if name in ids else self._tagged(name)
        for _ in range(int(back or 0)):
            at = self._parent(at) if at is not None else None
        if at is None:
            raise GitError(f"unknown revision {revision}")
        return at

    def _ancestors(self, index: int | None) -> list[int]:
        found: list[int] = []
        while index is not None:
            found.append(index)
            index = self._parent(index)
        return found

    def _tree(self, index: int) -> dict[str, str]:
        tree: dict[str, str] = {}
        for at in reversed(self._ancestors(index)):
            tree.update(self.history[at].writes)
        return tree

    def tags(self, pattern: str) -> tuple[str, ...]:
        names = (tag for commit in self.history for tag in commit.tags if tag not in self.unfetched)
        return tuple(sorted(name for name in names if fnmatchcase(name, pattern)))

    def log(self, path: str, *, since: str | None) -> tuple[Commit, ...]:
        seen = set(self._ancestors(self._resolve(since)) if since is not None else ())
        top = path.rstrip("/")
        return tuple(
            Commit(self.history[i].subject, self.history[i].body.rstrip("\n"))
            for i in self._ancestors(self._resolve("HEAD"))
            if i not in seen
            and (
                path == "."
                or any(p == top or p.startswith(f"{top}/") for p in self.history[i].writes)
            )
        )

    def has_commit(self, revision: str) -> bool:
        try:
            self._resolve(revision)
        except GitError:
            return False
        return True

    def fetch(self, revision: str) -> None:
        try:
            at = self._find(revision)
        except GitError as error:
            raise GitError(f"origin has no commit {revision}") from error
        self._fetched.add(at)

    def merge_base(self, one: str, other: str) -> str:
        common = set(self._ancestors(self._resolve(one)))
        return f"{max(i for i in self._ancestors(self._resolve(other)) if i in common):040x}"

    def patch_id(self, start: str, end: str) -> str:
        before, after = self._tree(self._resolve(start)), self._tree(self._resolve(end))
        change = sorted(
            (path, before.get(path), after.get(path))
            for path in before.keys() | after.keys()
            if before.get(path) != after.get(path)
        )
        return hashlib.sha256(repr(change).encode()).hexdigest() if change else ""

    def commit_files(self, revision: str) -> tuple[str, ...]:
        return tuple(sorted(self.history[self._resolve(revision)].writes))

    def worktree_state(self, path: Path | None = None) -> WorktreeState:
        _ = path
        head_idx = self._resolve("HEAD")
        return WorktreeState(
            head_sha=f"{head_idx:040x}",
            is_detached=True,
            is_dirty=False,
            untracked_files=(),
            branch=None,
        )
