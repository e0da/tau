"""Harness port (TEP-346): launch commands and screen classification per agent harness."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class ScreenStatus(StrEnum):
    """Classified state of a harness terminal screen."""

    WORKING = "working"
    WAITING_INPUT = "waiting_input"
    STUCK = "stuck"
    IDLE = "idle"
    EXITED = "exited"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ScreenState:
    """Result of classifying a captured terminal screen."""

    status: ScreenStatus
    stuck_kind: str | None = None
    snippet: str | None = None


class Harness(Protocol):
    """Port implemented by each agent harness adapter (Claude Code, Codex, Antigravity)."""

    @property
    def kind(self) -> str:
        """Canonical harness identifier (e.g. 'claude', 'codex', 'antigravity')."""
        ...

    def build_launch_cmd(self, task: str, cwd: str) -> tuple[str, ...]:
        """Command arguments to launch this harness for `task` in `cwd`."""
        ...

    def classify_screen(self, screen: str) -> ScreenState:
        """Classify captured terminal output into a ScreenState."""
        ...

    def prompt_answer(self, prompt_kind: str) -> str | None:
        """Return the text/key to answer a known startup prompt, or None if unknown."""
        ...

    def normalize_hook_event(self, event: str) -> str:
        """Normalize a native or canonical hook event name to canonical kebab-case."""
        ...

    def map_hook_exit(self, status: int) -> int:
        """Map a lefthook exit code to this harness's blocking exit-code convention."""
        ...
