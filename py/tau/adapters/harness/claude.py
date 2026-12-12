"""Claude Code harness adapter (TEP-0346)."""

from __future__ import annotations

from tau.contracts.harness import ScreenState, ScreenStatus

_TRUST_PATTERNS = (
    "Do you trust the files in this folder?",
    "Yes, proceed",
    "trust this folder",
)
_LOGIN_PATTERNS = (
    "Sign in to Claude",
    "Select login method",
    "Authentication required",
)
_CRASH_PATTERNS = (
    "Traceback (most recent call last):",
    "FATAL ERROR:",
    "UnhandledPromiseRejection",
)


def _is_claude_idle_screen(screen: str, last_line: str) -> bool:
    lower = screen.lower()
    is_claude_ui = "claude" in lower or "? for shortcuts" in lower
    return is_claude_ui and last_line in {">", "\u276f"}


def _last_non_empty_line(screen: str) -> str:
    for line in reversed(screen.splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _first_matching_line(screen: str, patterns: tuple[str, ...]) -> str | None:
    for line in screen.splitlines():
        lower = line.lower()
        for pat in patterns:
            if pat.lower() in lower:
                return line.strip()
    return None


class ClaudeHarness:
    """Harness adapter for Claude Code."""

    @property
    def kind(self) -> str:
        return "claude"

    def build_launch_cmd(self, task: str, cwd: str) -> tuple[str, ...]:
        del cwd
        return ("claude", task)

    def classify_screen(self, screen: str) -> ScreenState:
        state = ScreenState(status=ScreenStatus.UNKNOWN)
        last_line = _last_non_empty_line(screen)
        if (hit := _first_matching_line(screen, _TRUST_PATTERNS)) is not None:
            state = ScreenState(status=ScreenStatus.STUCK, stuck_kind="trust_prompt", snippet=hit)
        elif (hit := _first_matching_line(screen, _LOGIN_PATTERNS)) is not None:
            state = ScreenState(status=ScreenStatus.STUCK, stuck_kind="login", snippet=hit)
        elif (hit := _first_matching_line(screen, _CRASH_PATTERNS)) is not None:
            state = ScreenState(status=ScreenStatus.STUCK, stuck_kind="crash", snippet=hit)
        elif "esc to interrupt" in screen.lower():
            state = ScreenState(status=ScreenStatus.WORKING)
        elif _is_claude_idle_screen(screen, last_line):
            state = ScreenState(status=ScreenStatus.IDLE)
        return state

    def prompt_answer(self, prompt_kind: str) -> str | None:
        if prompt_kind == "trust_prompt":
            return "enter"
        return None
