"""`bus.subscription`: a topic pattern a member listens to, one durable consumer each."""

from __future__ import annotations

from tau.adapters.bus_nats import NatsBus, run_with
from tau.app.bus import connection
from tau.domain.bus import new_envelope, unwrap_state


def create(member: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.subscribe(member, topic)
        if topic.startswith("state."):  # a late subscriber gets the current value at once
            value, _ = await bus.state_get(topic.removeprefix("state."))
            if value is not None:
                await bus.publish(new_envelope(f"member.{member}", member, unwrap_state(value)[1]))

    run_with(connection.get(), go)


def delete(member: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.unsubscribe(member, topic)

    run_with(connection.get(), go)


def list(member: str) -> tuple[str, ...]:
    return run_with(connection.get(), lambda bus: bus.subscriptions(member))
