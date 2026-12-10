"""`bus.inbox`: every message waiting on a member's subscriptions."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from tau.adapters.bus.nats import NatsBus, run_with
from tau.app.bus import connection
from tau.contracts.bus import Envelope


def drain(
    member: str,
    *,
    wait_s: float = 0.5,
    on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
) -> tuple[Envelope, ...]:
    """Take every message delivered to the member, each at most once (model-0007)."""
    return run_with(
        connection.get(),
        lambda bus: bus.fetch(member, timeout=max(wait_s, 0.1), on_messages=on_messages),
    )


def watch(member: str, *, timeout_s: float, poll_s: float = 2.0) -> bool:
    """Poll the member's pending count (ADR-0005): True when messages wait, False on timeout."""

    async def go(bus: NatsBus) -> bool:
        deadline = time.monotonic() + timeout_s
        while True:
            if await bus.waiting(member):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(poll_s)

    return run_with(connection.get(), go)
