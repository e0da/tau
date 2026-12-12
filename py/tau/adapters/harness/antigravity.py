"""Antigravity harness adapter (TEP-0346)."""

from __future__ import annotations

from tau.contracts.harness import ScreenState, ScreenStatus

_LOGIN_PATTERNS = (
    "Sign in to Antigravity",
    "agy login",
)


def _first_matching_line(screen: str, patterns: tuple[str, ...]) -> str | None:
    for line in screen.splitlines():
        lower = line.lower()
        for pat in patterns:
            if pat.lower() in lower:
                return line.strip()
    return None


class AntigravityHarness:
    """Harness adapter for Antigravity CLI (`agy`)."""

    @property
    def kind(self) -> str:
        return "antigravity"

    def build_launch_cmd(self, task: str, cwd: str) -> tuple[str, ...]:
        del cwd
        return ("agy", task)

    def classify_screen(self, screen: str) -> ScreenState:
        if (hit := _first_matching_line(screen, _LOGIN_PATTERNS)) is not None:
            return ScreenState(status=ScreenStatus.STUCK, stuck_kind="login", snippet=hit)
        return ScreenState(status=ScreenStatus.UNKNOWN)

    def prompt_answer(self, prompt_kind: str) -> str | None:
        del prompt_kind
        return None
