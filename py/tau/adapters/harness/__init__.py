"""Harness adapters (TEP-0346): Claude Code, Codex, and Antigravity."""

from __future__ import annotations

from tau.adapters.harness.antigravity import AntigravityHarness
from tau.adapters.harness.claude import ClaudeHarness
from tau.adapters.harness.codex import CodexHarness
from tau.contracts.harness import Harness, ScreenState, ScreenStatus

ALL_HARNESSES: tuple[Harness, ...] = (
    ClaudeHarness(),
    CodexHarness(),
    AntigravityHarness(),
)


def classify_any_screen(screen: str) -> ScreenState:
    """Classify a terminal screen across all known harness adapters."""
    for harness in ALL_HARNESSES:
        state = harness.classify_screen(screen)
        if state.status != ScreenStatus.UNKNOWN:
            return state
    return ScreenState(status=ScreenStatus.UNKNOWN)
