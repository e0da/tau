"""Ports and payloads for running one git hook command (`repo.git_hook.run`)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class CommandResult:
    status: int
    output: bytes


@dataclass(frozen=True)
class HookSite:
    """Where a git hook runs, read when its command has failed."""

    log_dir: Path
    worktree: Path
    branch: str | None
    head: str | None
    uptime: str
    at: datetime


@dataclass(frozen=True)
class GitHookRun:
    status: int
    kept: Path | None


class CommandPort(Protocol):
    """Runs a command, streaming its merged stdout and stderr while capturing them."""

    def run(self, argv: Sequence[str]) -> CommandResult: ...


class SitePort(Protocol):
    def site(self) -> HookSite: ...
    def keep(self, path: Path, data: bytes) -> None: ...
