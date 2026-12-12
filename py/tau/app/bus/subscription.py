"""`bus.subscription`: a topic pattern a member listens to, one durable consumer each."""

from __future__ import annotations

from tau.contracts.bus import Bus
from tau.domain.bus import new_envelope, unwrap_state


async def create(member: str, topic: str, *, bus: Bus) -> None:
    await bus.subscribe(member, topic)
    if topic.startswith("state."):  # a late subscriber gets the current value at once
        value, _ = await bus.state_get(topic.removeprefix("state."))
        if value is not None:
            await bus.publish(new_envelope(f"member.{member}", member, unwrap_state(value)[1]))


async def delete(member: str, topic: str, *, bus: Bus) -> None:
    await bus.unsubscribe(member, topic)


async def list(member: str, *, bus: Bus) -> tuple[str, ...]:
    return tuple(s.topic for s in await bus.subscriptions() if s.member == member)
