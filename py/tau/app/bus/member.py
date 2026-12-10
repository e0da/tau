"""`bus.member`: a pane (or any process) that has joined the bus."""

from __future__ import annotations

from tau.contracts.bus import Bus, BusError
from tau.contracts.terminal import Terminal
from tau.domain.bus import direct_topic, parse_member


def get(*, terminal: Terminal) -> str:
    """This pane's member, from the terminal that hosts it."""
    return parse_member(terminal.identity())


async def join(member: str, label: str | None, *, bus: Bus, terminal: Terminal) -> None:
    """Make this pane a member: its own topic, an optional unique label, the pane's label."""
    topics = [f"member.{member}"]
    if label is not None:
        topics.append(direct_topic(label))
        holder = await bus.claim_label(label, member)
        if holder is not None:
            raise BusError(f"label {label!r} is already held by member {holder}")
    for topic in topics:
        await bus.subscribe(member, topic)
    if label is not None:
        terminal.rename(label)


async def leave(member: str, *, bus: Bus) -> None:
    for subscription in await bus.subscriptions():
        if subscription.member == member:
            await bus.unsubscribe(member, subscription.topic)
    await bus.release_labels(member)
