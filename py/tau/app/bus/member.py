"""`bus.member`: a pane (or any process) that has joined the bus."""

from __future__ import annotations

from tau.adapters.bus.nats import NatsBus, run_with
from tau.adapters.terminal_rex import RexTerminal
from tau.app.bus import connection
from tau.contracts.bus import BusError
from tau.contracts.terminal import Terminal
from tau.domain.bus import direct_topic, parse_member


def get(host: Terminal | None = None) -> str:
    """This pane's member, from its terminal (Rex unless another is given)."""
    return parse_member((host or RexTerminal()).identity())


def join(member: str, label: str | None, host: Terminal | None = None) -> None:
    """Make this pane a member: its own topic, an optional unique label, the Rex block label."""

    async def go(bus: NatsBus) -> None:
        topics = [f"member.{member}"]
        if label is not None:
            topics.append(direct_topic(label))
            holder = await bus.claim_label(label, member)
            if holder is not None:
                raise BusError(f"label {label!r} is already held by member {holder}")
        for topic in topics:
            await bus.subscribe(member, topic)

    run_with(connection.get(), go)
    if label is not None:
        (host or RexTerminal()).rename(label)


def leave(member: str) -> None:
    async def go(bus: NatsBus) -> None:
        for subscription in await bus.subscriptions():
            if subscription.member == member:
                await bus.unsubscribe(member, subscription.topic)
        await bus.release_labels(member)

    run_with(connection.get(), go)
