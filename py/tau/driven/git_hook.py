"""Default CommandPort and SitePort for `repo.git_hook.run`: subprocess, git and the file system."""

from __future__ import annotations

import io
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from tau.contracts.git_hook import CommandResult, HookSite


class SubprocessCommand:
    def run(self, argv: Sequence[str]) -> CommandResult:
        chunks: list[bytes] = []
        with subprocess.Popen(list(argv), stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            stream = cast(io.BufferedReader, proc.stdout)
            while chunk := stream.read1(65536):
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                chunks.append(chunk)
        return CommandResult(status=proc.returncode, output=b"".join(chunks))


class GitSite:
    """The repo the hook runs in, from git as the hook's environment points it."""

    def __init__(self, *, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> None:
        self._cwd = cwd
        self._env = None if env is None else dict(env)

    def _git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=self._cwd,
            env=self._env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _known(self, *args: str) -> str:
        proc = self._git(*args)
        proc.check_returncode()
        return proc.stdout.strip()

    def _maybe(self, *args: str) -> str | None:
        # An unborn branch has no head, and a detached head has no branch.
        proc = self._git(*args)
        return proc.stdout.strip() if proc.returncode == 0 else None

    def site(self) -> HookSite:
        common = Path(self._known("rev-parse", "--path-format=absolute", "--git-common-dir"))
        return HookSite(
            log_dir=common / "hook-logs",
            worktree=Path(self._known("rev-parse", "--show-toplevel")),
            branch=self._maybe("symbolic-ref", "--short", "HEAD"),
            head=self._maybe("rev-parse", "--short", "HEAD"),
            uptime=subprocess.run(
                ["uptime"], capture_output=True, text=True, check=True
            ).stdout.strip(),
            at=datetime.now(UTC),
        )

    def keep(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
