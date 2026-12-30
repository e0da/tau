"""Real JetStream coverage for a wake signal that leaves delivery to the receiver."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from nats.js.client import JetStreamContext
from typeid import TypeID

from tau import composition
from tau.adapters.bus.nats import connect
from tau.contracts.bus import Envelope

pytestmark = pytest.mark.integration


def envelope(topic: str) -> Envelope:
    return Envelope(str(TypeID(prefix="message")), topic, "sender", datetime.now(UTC), 0, "wake")


def test_wake_rechecks_unread_on_start_without_draining_it(leaf: str) -> None:
    del leaf

    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        topic = f"member.{member}"
        arriving = envelope(topic)
        async with connect(composition.bus_settings()) as bus:
            await bus.subscribe(member, topic)
            await bus.publish(arriving)
            assert await bus.wait_for_inbox(member, timeout=5)
            assert await bus.waiting(member) == 1
            assert await bus.fetch(member, timeout=1) == (arriving,)

    asyncio.run(scenario())


def test_wake_ignores_unrelated_topics_and_signals_subscribed_arrivals(
    leaf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del leaf

    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        topic = f"member.{member}"
        arriving = envelope(f"{topic}.job")
        armed = asyncio.Event()
        fetch = JetStreamContext.PullSubscription.fetch

        async def observe_fetch(
            subscription: JetStreamContext.PullSubscription, batch: int = 1, timeout: float = 5
        ) -> object:
            if batch == 1:
                armed.set()
            return await fetch(subscription, batch, timeout)

        async with connect(composition.bus_settings()) as bus:
            await bus.subscribe(member, f"{topic}.>")
            await bus.subscribe(member, f"{topic}.job")
            assert not await bus.wait_for_inbox(member, timeout=0.1)

            monkeypatch.setattr(JetStreamContext.PullSubscription, "fetch", observe_fetch)
            watcher = asyncio.create_task(bus.wait_for_inbox(member, timeout=5))
            await asyncio.wait_for(armed.wait(), timeout=3)
            subscriptions = [entry for entry in await bus.subscriptions() if entry.member == member]
            assert len(subscriptions) == 2
            await bus.publish(envelope("unrelated.job"))
            assert not watcher.done()
            await bus.publish(arriving)
            assert await watcher
            assert await bus.fetch(member, timeout=1) == (arriving,)
            assert not await bus.wait_for_inbox(member, timeout=0.1)

    asyncio.run(scenario())
