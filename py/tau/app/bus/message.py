"""`bus.message`: one published item on a topic."""

from __future__ import annotations

from tau.adapters.bus.nats import NatsBus, run_with
from tau.app.bus import connection
from tau.contracts.bus import BusError, Envelope
from tau.domain.bus import direct_topic, new_envelope, subject_matches


def publish(publisher: str, topic: str, body: str, *, hops: int = 0) -> Envelope:
    env = new_envelope(topic, publisher, body, hops=hops)
    run_with(connection.get(), lambda bus: bus.publish(env))
    return env


def send(publisher: str, target: str, body: str) -> Envelope:
    """A direct message: fails, naming the target, when no member subscribes to it."""
    topic = direct_topic(target)

    async def go(bus: NatsBus) -> Envelope:
        if not any(subject_matches(s.topic, topic) for s in await bus.subscriptions()):
            raise BusError(f"no member is subscribed to {target!r}")
        env = new_envelope(topic, publisher, body)
        await bus.publish(env)
        return env

    return run_with(connection.get(), go)
