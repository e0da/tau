"""Antigravity CLI hook codec: PreInvocation steers mid-turn, Stop gates going idle."""

from __future__ import annotations

import json
from typing import Literal

from tau.contracts.mail import HookDecision, HookInput

# Antigravity Stop hook ExecutorTerminationReason values that must never be blocked.
TERMINAL_REASONS = frozenset(
    {
        "USER_CANCELED",
        "ERROR",
        "MAX_INVOCATIONS",
        "MAX_FORCED_INVOCATIONS",
        "MAX_TOKEN_BUDGET_EXCEEDED",
    }
)


class AntigravityCodec:
    """Reads Antigravity CLI hook stdin JSON and writes its stdout JSON."""

    def parse(self, raw: str) -> HookInput:
        data = json.loads(raw)
        event: Literal["pre", "stop"] = "stop" if data.get("hookEventName") == "Stop" else "pre"
        passthrough = event == "stop" and data.get("terminationReason") in TERMINAL_REASONS
        return HookInput(
            event=event,
            continuing=bool(data.get("continuationActive", False)),
            passthrough=passthrough,
        )

    def render(self, event: Literal["pre", "stop"], decision: HookDecision) -> str:
        if event == "stop":
            if not decision.block_idle:
                return "{}"
            return json.dumps({"decision": "continue", "reason": decision.inject})
        if not decision.inject:
            return "{}"
        return json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": decision.inject}}]})
