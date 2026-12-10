"""The git port's driver: the `git` command, run through the process port."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.git import Commit
from tau.contracts.process import Process


class CliGit:
    """git in the repository holding `at`."""

    def __init__(self, process: Process, at: Path) -> None:
        self._process = process
        self._at = at

    def _git(self, *args: str) -> str:
        return self._process.run(["git", *args], cwd=self._at).checked().out

    def tags(self, pattern: str) -> tuple[str, ...]:
        return tuple(self._git("tag", "--list", pattern).splitlines())

    def log(self, path: str, *, since: str | None) -> tuple[Commit, ...]:
        revisions = f"{since}..HEAD" if since is not None else "HEAD"
        top = ":(top)" if path == "." else f":(top){path}"  # git reads `:(top).` as no path
        out = self._git("log", "-z", "--format=%s%x1f%b", revisions, "--", top)
        return tuple(
            Commit(subject, body.rstrip("\n"))
            for subject, _, body in (record.partition("\x1f") for record in out.split("\0"))
            if subject
        )
