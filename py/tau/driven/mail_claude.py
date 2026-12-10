"""Claude Code hook codec: PostToolUse steers mid-turn, Stop gates going idle."""

from __future__ import annotations

import json
from typing import Literal

from tau.contracts.mail import HookDecision, HookInput


class ClaudeCodec:
    """Reads Claude Code hook stdin JSON and writes its stdout JSON."""

    def parse(self, raw: str) -> HookInput:
        data = json.loads(raw)
        event = "stop" if data.get("hook_event_name") == "Stop" else "pre"
        return HookInput(event=event, continuing=bool(data.get("stop_hook_active", False)))

    def render(self, event: Literal["pre", "stop"], decision: HookDecision) -> str:
        if event == "stop":
            if not decision.block_idle:
                return "{}"
            return json.dumps({"decision": "block", "reason": decision.inject})
        if not decision.inject:
            return "{}"
        output = {"hookEventName": "PostToolUse", "additionalContext": decision.inject}
        return json.dumps({"hookSpecificOutput": output})
