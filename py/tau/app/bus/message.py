"""`bus.message`: one published item on a topic."""

from __future__ import annotations

from tau.contracts.bus import Bus, BusError, Envelope
from tau.domain.bus import direct_topic, new_envelope, subject_matches


async def publish(publisher: str, topic: str, body: str, *, hops: int = 0, bus: Bus) -> Envelope:
    env = new_envelope(topic, publisher, body, hops=hops)
    await bus.publish(env)
    return env


async def send(publisher: str, target: str, body: str, *, bus: Bus) -> Envelope:
    """A direct message: fails, naming the target, when no member subscribes to it."""
    topic = direct_topic(target)
    if not any(subject_matches(s.topic, topic) for s in await bus.subscriptions()):
        raise BusError(f"no member is subscribed to {target!r}")
    env = new_envelope(topic, publisher, body)
    await bus.publish(env)
    return env
