"""The git port's driver: the `git` command, run through the process port."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.git import Commit, GitError
from tau.contracts.process import Exit, Process


class CliGit:
    """git in the repository holding `at`."""

    def __init__(self, process: Process, at: Path) -> None:
        self._process = process
        self._at = at

    def _git(self, *args: str, stdin: bytes = b"") -> Exit:
        done = self._process.run(["git", *args], cwd=self._at, stdin=stdin)
        if done.status != 0:
            stderr = done.stderr.decode(errors="replace").strip()
            raise GitError(f"git {args[0]} exited {done.status}: {stderr}")
        return done

    def tags(self, pattern: str) -> tuple[str, ...]:
        return tuple(self._git("tag", "--list", pattern).out.splitlines())

    def log(self, path: str, *, since: str | None) -> tuple[Commit, ...]:
        revisions = f"{since}..HEAD" if since is not None else "HEAD"
        top = ":(top)" if path == "." else f":(top){path}"  # git reads `:(top).` as no path
        out = self._git("log", "-z", "--format=%s%x1f%b", revisions, "--", top).out
        return tuple(
            Commit(subject, body.rstrip("\n"))
            for subject, _, body in (record.partition("\x1f") for record in out.split("\0"))
            if subject
        )

    def has_commit(self, revision: str) -> bool:
        argv = ["git", "cat-file", "-e", f"{revision}^{{commit}}"]
        return self._process.run(argv, cwd=self._at).status == 0

    def fetch(self, revision: str) -> None:
        self._git("fetch", "-q", "origin", revision)

    def merge_base(self, one: str, other: str) -> str:
        return self._git("merge-base", one, other).out.strip()

    def patch_id(self, start: str, end: str) -> str:
        diff = self._git("diff", "--no-ext-diff", "--no-textconv", start, end).stdout
        # --verbatim keeps whitespace: in Python an indent is a code change.
        return self._git("patch-id", "--verbatim", stdin=diff).out.split(" ", 1)[0]

    def commit_files(self, revision: str) -> tuple[str, ...]:
        out = self._git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", revision).out
        return tuple(line for line in out.splitlines() if line)
