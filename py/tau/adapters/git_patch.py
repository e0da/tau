"""Default PatchPort: compares a PR's own change at two commits with `git patch-id --verbatim`."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path


class SubprocessPatchIds:
    """Patch ids from the repo at `repo`, fetching a reviewed commit by SHA when it is missing."""

    def __init__(self, repo: Path, *, env: Mapping[str, str] | None = None) -> None:
        self._repo = repo
        self._env = None if env is None else dict(env)

    def _git(self, *args: str, stdin: bytes | None = None) -> bytes:
        return subprocess.run(
            ["git", *args],
            cwd=self._repo,
            env=self._env,
            input=stdin,
            capture_output=True,
            check=True,
        ).stdout

    def _patch_id(self, start: str, end: str) -> bytes:
        diff = self._git("diff", "--no-ext-diff", "--no-textconv", start, end)
        # --verbatim keeps whitespace: in Python an indent is a code change.
        return self._git("patch-id", "--verbatim", stdin=diff).split(b" ", 1)[0]

    def same_change(self, *, base: str, head: str, reviewed: str, commits: int) -> bool:
        """True when the PR's change at `reviewed` (its last `commits` commits) equals head's.

        An empty change is never the same change: it would match any other empty change.
        """
        reviewed_id, head_id = self.change_ids(
            base=base, head=head, reviewed=reviewed, commits=commits
        )
        return bool(head_id) and head_id == reviewed_id

    def change_ids(self, *, base: str, head: str, reviewed: str, commits: int) -> tuple[str, str]:
        """Patch-ids of the PR's own change at `reviewed` and at `head`; empty when it has none."""
        if commits < 1:
            return "", ""
        for sha in (base, head, reviewed):
            if subprocess.run(
                ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
                cwd=self._repo,
                env=self._env,
                capture_output=True,
                check=False,
            ).returncode:
                self._git("fetch", "-q", "origin", sha)
        start = self._git("merge-base", base, head).decode().strip()
        head_id = self._patch_id(start, head).decode()
        return self._patch_id(f"{reviewed}~{commits}", reviewed).decode(), head_id
