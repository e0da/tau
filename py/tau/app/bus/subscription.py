"""`bus.subscription`: a topic pattern a member listens to, one durable consumer each."""

from __future__ import annotations

from tau.adapters.bus.nats import NatsBus, run_with
from tau.app.bus import connection
from tau.domain.bus import new_envelope


def create(member: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.subscribe(member, topic)
        if topic.startswith("state."):  # a late subscriber gets the current value at once
            value, _ = await bus.state_get(topic.removeprefix("state."))
            if value is not None:
                await bus.publish(new_envelope(f"member.{member}", member, value.decode()))

    run_with(connection.get(), go)


def delete(member: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.unsubscribe(member, topic)

    run_with(connection.get(), go)


def list(member: str) -> tuple[str, ...]:
    async def go(bus: NatsBus) -> tuple[str, ...]:
        return tuple(s.topic for s in await bus.subscriptions() if s.member == member)

    return run_with(connection.get(), go)
