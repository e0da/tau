"""Default ChangeDiffPort backed by the local `git` CLI (S-106)."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

_DIFF = ("diff", "--binary", "--full-index", "--no-ext-diff", "--no-textconv")


class SubprocessChangeDiffs:
    """Byte-exact diffs from the repo at `repo`, fetching commits by full SHA when missing."""

    def __init__(self, repo: Path, *, env: Mapping[str, str] | None = None) -> None:
        self._repo = repo
        self._env = None if env is None else dict(env)

    def _git(self, *args: str) -> bytes:
        res = subprocess.run(
            ["git", *args], cwd=self._repo, env=self._env, capture_output=True, check=False
        )
        if res.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)}: {res.stderr.decode(errors='replace')}")
        return res.stdout

    def _ensure(self, sha: str) -> None:
        present = subprocess.run(
            ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
            cwd=self._repo,
            env=self._env,
            capture_output=True,
            check=False,
        )
        if present.returncode != 0:
            self._git("fetch", "--quiet", "--no-tags", "origin", sha)

    def change_diff(self, base_sha: str, head_sha: str) -> tuple[bytes, int]:
        self._ensure(base_sha)
        self._ensure(head_sha)
        merge_base = self._git("merge-base", base_sha, head_sha).decode().strip()
        commits = int(self._git("rev-list", "--count", f"{merge_base}..{head_sha}"))
        return self._git(*_DIFF, merge_base, head_sha), commits

    def reviewed_diff(self, reviewed_sha: str, commits: int) -> bytes:
        self._ensure(reviewed_sha)
        return self._git(*_DIFF, f"{reviewed_sha}~{commits}", reviewed_sha)

    def boundary_in_base(self, reviewed_sha: str, commits: int, base_sha: str) -> bool:
        boundary = self._git("rev-parse", f"{reviewed_sha}~{commits}").decode().strip()
        ancestor = subprocess.run(
            ["git", "merge-base", "--is-ancestor", boundary, base_sha],
            cwd=self._repo,
            env=self._env,
            capture_output=True,
            check=False,
        )
        if ancestor.returncode == 0:
            return True
        if ancestor.returncode != 1:
            raise RuntimeError(f"git merge-base --is-ancestor: {ancestor.stderr.decode()}")
        if self._git("cherry", base_sha, boundary, f"{boundary}~1").startswith(b"-"):
            return True
        tree = self._git("rev-parse", f"{boundary}^{{tree}}").strip()
        merge_base = self._git("merge-base", boundary, base_sha).decode().strip()
        base_trees = self._git("log", "--first-parent", "--format=%T", f"{merge_base}..{base_sha}")
        return tree in base_trees.split()
