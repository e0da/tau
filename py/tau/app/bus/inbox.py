"""`bus.inbox`: every message waiting on a member's subscriptions."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from tau.app.bus.wake import update as record_receiver_ack
from tau.contracts.bus import Bus, Envelope
from tau.domain.bus import state_envelope, unwrap_state


async def _publish_state_events(bus: Bus) -> None:
    """Publish every `bus_state` revision past the watermark, in one ordered read.

    A writer that crashed between its state write and its publish leaves an unpublished revision;
    the next drain or watch publishes it, with the revision-derived id so duplicates collapse.
    Internal `wake.*` state keys are skipped so wake bookkeeping never causes a bus event storm.
    """
    watermark, watermark_revision = await bus.state_watermark_get()
    highest = watermark
    for key, raw, seq in await bus.state_revisions_since(watermark):
        highest = max(highest, seq)
        if key.startswith("wake."):
            continue
        publisher, body = unwrap_state(raw)
        await bus.publish(state_envelope(key, publisher, body, seq))
    if highest > watermark:
        await bus.state_watermark_advance(highest, watermark_revision)


async def drain(
    member: str,
    *,
    wait_s: float = 0.5,
    on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
    bus: Bus,
) -> tuple[Envelope, ...]:
    """Take pending messages for the member (at-least-once) and record committed receiver ACKs."""
    await _publish_state_events(bus)
    envelopes = await bus.fetch(member, timeout=max(wait_s, 0.1), on_messages=on_messages)
    if envelopes:
        await record_receiver_ack(member, tuple(e.id for e in envelopes), bus=bus)
    return envelopes


async def watch(member: str, *, timeout_s: float, poll_s: float = 2.0, bus: Bus) -> bool:
    """Poll the member's pending count (ADR-0005): True when messages wait, False on timeout."""
    deadline = time.monotonic() + timeout_s
    while True:
        await _publish_state_events(bus)
        if await bus.waiting(member):
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(poll_s)
