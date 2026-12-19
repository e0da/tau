"""Harness adapters (TEP-346): Claude Code, Codex, and Antigravity."""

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
_HARNESS_BY_KIND: dict[str, Harness] = {h.kind: h for h in ALL_HARNESSES}


def get_harness(kind: str) -> Harness:
    """Resolve a harness adapter by canonical kind name."""
    harness = _HARNESS_BY_KIND.get(kind)
    if harness is None:
        supported = ", ".join(sorted(_HARNESS_BY_KIND))
        raise ValueError(f"Unknown harness {kind!r} (expected one of: {supported})")
    return harness


def classify_any_screen(screen: str) -> ScreenState:
    """Classify a terminal screen across all known harness adapters."""
    for harness in ALL_HARNESSES:
        state = harness.classify_screen(screen)
        if state.status != ScreenStatus.UNKNOWN:
            return state
    return ScreenState(status=ScreenStatus.UNKNOWN)
