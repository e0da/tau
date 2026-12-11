"""`bus.inbox`: every message waiting on a member's subscriptions."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from tau.contracts.bus import Bus, Envelope


async def drain(
    member: str,
    *,
    wait_s: float = 0.5,
    on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
    bus: Bus,
) -> tuple[Envelope, ...]:
    """Take pending messages for the member (at-least-once; handlers must be idempotent)."""
    return await bus.fetch(member, timeout=max(wait_s, 0.1), on_messages=on_messages)


async def watch(member: str, *, timeout_s: float, poll_s: float = 2.0, bus: Bus) -> bool:
    """Poll the member's pending count (ADR-0005): True when messages wait, False on timeout."""
    deadline = time.monotonic() + timeout_s
    while True:
        if await bus.waiting(member):
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(poll_s)
