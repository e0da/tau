"""Pure agent-mail rules: message naming and the silent-peer alarm (model-0006)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Literal

from tau.contracts.mail import HookDecision, Message

HookEvent = Literal["pre", "stop"]


def message_name(sent_at: datetime, sender: str) -> str:
    """Name a message so names sort oldest first and carry the sender."""
    return f"{sent_at.strftime('%Y%m%dT%H%M%S%fZ')}-{sender}.md"


def sender_of(name: str) -> str:
    """Read the sender back out of a message name."""
    return name.removesuffix(".md").split("-", 1)[1]


def silent_peers(
    now: datetime,
    max_age: timedelta,
    heartbeats: Mapping[str, datetime],
    unread: Mapping[str, int],
) -> tuple[str, ...]:
    """Peers with unread mail whose heartbeat is missing or older than max_age."""
    return tuple(
        sorted(
            agent
            for agent, count in unread.items()
            if count > 0 and (agent not in heartbeats or now - heartbeats[agent] > max_age)
        )
    )


ARM_REMINDER = (
    "No mail listener is running: start `tau mail watch` in the background before going idle."
)


def render(messages: Sequence[Message]) -> str:
    """Render messages for injection into an agent's context."""
    return "\n\n".join(f"[agent mail {m.name} from {m.sender}]\n{m.body}" for m in messages)


def hook_decision(
    event: HookEvent,
    unread: Sequence[Message],
    *,
    listener_armed: bool,
    continuing: bool,
    passthrough: bool = False,
) -> HookDecision:
    """Steer on every hook; at stop, refuse idle while mail is unread or no listener is armed.

    `continuing` (the harness already re-entered once for this stop) waives only the
    listener reminder, so a missing listener cannot loop; new mail always re-enters.
    `passthrough` lets terminal stop reasons exit without blocking or injecting.
    """
    if passthrough:
        return HookDecision()
    if unread:
        return HookDecision(inject=render(unread), block_idle=event == "stop")
    if event == "stop" and not listener_armed and not continuing:
        return HookDecision(inject=ARM_REMINDER, block_idle=True)
    return HookDecision()
