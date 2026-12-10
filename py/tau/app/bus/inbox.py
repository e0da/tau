"""`bus.inbox`: every message waiting on a member's subscriptions."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from tau.adapters.bus_nats import NatsBus, run_with
from tau.app.bus import connection
from tau.domain.bus import Envelope, state_envelope, unwrap_state


async def _publish_state_events(bus: NatsBus) -> None:
    """Publish every `bus_state` revision past the watermark, with ONE ordered consumer.

    A writer that crashed between its KV write and its publish leaves an unpublished revision;
    the next drain or watch publishes it, with the revision-derived id so duplicates collapse.
    """
    watermark, wm_rev = await bus.state_watermark_get()
    entries = await bus.state_revisions_since(watermark)
    if not entries:
        return
    highest = watermark
    for key, raw, seq in entries:
        publisher, body = unwrap_state(raw)
        env = state_envelope(key, publisher, body, seq)
        await bus.publish(env, transport_id=env.id)
        highest = max(highest, seq)
    if highest > watermark:
        await bus.state_watermark_advance(highest, wm_rev)


def drain(
    member: str,
    *,
    wait_s: float = 0.5,
    on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
) -> tuple[Envelope, ...]:
    """Take pending messages for the member (at-least-once; handlers must be idempotent)."""

    async def go(bus: NatsBus) -> tuple[Envelope, ...]:
        await _publish_state_events(bus)
        return await bus.fetch(member, timeout=max(wait_s, 0.1), on_messages=on_messages)

    return run_with(connection.get(), go)


def watch(member: str, *, timeout_s: float, poll_s: float = 2.0) -> bool:
    """Poll the member's pending count (ADR-0005): True when messages wait, False on timeout."""

    async def go(bus: NatsBus) -> bool:
        deadline = time.monotonic() + timeout_s
        while True:
            await _publish_state_events(bus)
            if await bus.waiting(member):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(poll_s)

    return run_with(connection.get(), go)
