"""Codex harness adapter (TEP-346)."""

from __future__ import annotations

from tau.contracts.harness import ScreenState, ScreenStatus

_TRUST_PATTERNS = (
    "Do you trust the contents of this directory?",
    "trust this directory",
)
_LOGIN_PATTERNS = (
    "Sign in with ChatGPT",
    "OPENAI_API_KEY",
)


def _first_matching_line(screen: str, patterns: tuple[str, ...]) -> str | None:
    for line in screen.splitlines():
        lower = line.lower()
        for pat in patterns:
            if pat.lower() in lower:
                return line.strip()
    return None


_HOOK_EVENTS: dict[str, str] = {
    "PreToolUse": "pre-tool-use",
    "SessionStart": "session-start",
}


def _normalize_event(event: str) -> str:
    stripped = event.strip()
    if stripped in _HOOK_EVENTS:
        return _HOOK_EVENTS[stripped]
    return stripped.lower().replace("_", "-")


class CodexHarness:
    """Harness adapter for Codex CLI."""

    @property
    def kind(self) -> str:
        return "codex"

    def build_launch_cmd(self, task: str, cwd: str) -> tuple[str, ...]:
        del cwd
        return ("codex", task)

    def classify_screen(self, screen: str) -> ScreenState:
        if (hit := _first_matching_line(screen, _TRUST_PATTERNS)) is not None:
            return ScreenState(status=ScreenStatus.STUCK, stuck_kind="trust_prompt", snippet=hit)
        if (hit := _first_matching_line(screen, _LOGIN_PATTERNS)) is not None:
            return ScreenState(status=ScreenStatus.STUCK, stuck_kind="login", snippet=hit)
        return ScreenState(status=ScreenStatus.UNKNOWN)

    def prompt_answer(self, prompt_kind: str) -> str | None:
        if prompt_kind == "trust_prompt":
            return "enter"
        return None

    def normalize_hook_event(self, event: str) -> str:
        return _normalize_event(event)

    def map_hook_exit(self, status: int) -> int:
        return status
