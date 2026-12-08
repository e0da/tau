"""Pure agent-mail rules: message naming and the silent-peer alarm (model-0006)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta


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
