"""Real JetStream coverage for a wake signal that leaves delivery to the receiver."""

# pyright: reportUnknownMemberType=false

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import nats
import pytest
from nats.errors import ConnectionClosedError
from nats.js.api import StreamInfo
from nats.js.client import JetStreamContext
from nats.js.errors import FetchDisconnectedError
from typeid import TypeID

from tau import composition
from tau.adapters.bus.nats import HUB_STREAM, connect
from tau.app.bus import inbox, wake
from tau.contracts.bus import BusError, Envelope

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
            witness = str(TypeID(prefix="member"))
            await bus.subscribe(witness, topic)
            await bus.subscribe(member, topic)
            await bus.publish(arriving)
            assert await bus.wait_for_inbox(witness, timeout=5)
            assert await bus.waiting(member) == 1
            assert await bus.wait_for_inbox(member, timeout=5)
            assert await bus.waiting(member) == 1
            assert await bus.fetch(member, timeout=1) == (arriving,)

    asyncio.run(scenario())


def test_wake_scopes_exact_member_and_checks_immediate_deadlines(leaf: str) -> None:
    del leaf

    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        adjacent = f"{member}_adjacent"
        topic = f"member.{member}"
        adjacent_topic = f"member.{adjacent}"
        async with connect(composition.bus_settings()) as bus:
            await bus.subscribe(adjacent, adjacent_topic)
            await bus.publish(envelope(adjacent_topic))
            assert await bus.wait_for_inbox(adjacent, timeout=5)
            with pytest.raises(BusError, match="no durable bus subscriptions"):
                await bus.wait_for_inbox(member, timeout=0)
            await bus.subscribe(member, topic)
            assert not await bus.wait_for_inbox(member, timeout=0)
            assert await bus.pending_inbox_ids(member) == ()
            with pytest.raises(BusError, match="timeout must be finite"):
                await bus.wait_for_inbox(member, timeout=float("inf"))

    asyncio.run(scenario())


def test_wake_removes_observers_on_timeout_disconnect_and_cancellation(
    leaf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        settings = composition.bus_settings()
        inspector = await nats.connect(leaf)
        hub = inspector.jetstream(domain=settings.hub_domain)

        async def assert_clean() -> None:
            consumers = await hub.consumers_info(HUB_STREAM)
            assert len(consumers) == 1 and consumers[0].config.durable_name

        try:
            async with connect(settings) as bus:
                await bus.subscribe(member, f"member.{member}")
                assert not await bus.wait_for_inbox(member, timeout=0.1)
                await assert_clean()

                async def disconnect(
                    subscription: JetStreamContext.PullSubscription,
                    batch: int = 1,
                    timeout: float = 5,
                ) -> None:
                    del subscription, batch, timeout
                    raise FetchDisconnectedError()

                with monkeypatch.context() as patch:
                    patch.setattr(JetStreamContext.PullSubscription, "fetch", disconnect)
                    assert not await bus.wait_for_inbox(member, timeout=1)
                await assert_clean()

                async def connection_closed(
                    subscription: JetStreamContext.PullSubscription,
                    batch: int = 1,
                    timeout: float = 5,
                ) -> None:
                    del subscription, batch, timeout
                    raise ConnectionClosedError()

                with (
                    monkeypatch.context() as patch,
                    pytest.raises(BusError, match="inbox wake observer unavailable"),
                ):
                    patch.setattr(JetStreamContext.PullSubscription, "fetch", connection_closed)
                    await bus.wait_for_inbox(member, timeout=1)
                await assert_clean()

                armed = asyncio.Event()
                real_fetch = JetStreamContext.PullSubscription.fetch

                async def watch_fetch(
                    subscription: JetStreamContext.PullSubscription,
                    batch: int = 1,
                    timeout: float = 5,
                ) -> object:
                    armed.set()
                    return await real_fetch(subscription, batch, timeout)

                monkeypatch.setattr(JetStreamContext.PullSubscription, "fetch", watch_fetch)
                watcher = asyncio.create_task(bus.wait_for_inbox(member, timeout=5))
                await asyncio.wait_for(armed.wait(), timeout=3)
                watcher.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await watcher
                await assert_clean()
        finally:
            await inspector.close()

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


def test_wake_treats_an_observer_arrival_as_a_hint_after_the_receiver_drained(
    leaf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del leaf

    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        topic = f"member.{member}"
        arriving = envelope(topic)
        checking = asyncio.Event()
        proceed = asyncio.Event()
        async with connect(composition.bus_settings()) as bus:
            await bus.subscribe(member, topic)
            read_backlog = bus.pending_inbox_ids

            async def delayed_backlog(target: str) -> tuple[str, ...]:
                checking.set()
                await proceed.wait()
                return await read_backlog(target)

            monkeypatch.setattr(bus, "pending_inbox_ids", delayed_backlog)
            watcher = asyncio.create_task(bus.wait_for_inbox(member, timeout=0.2))
            await asyncio.wait_for(checking.wait(), timeout=3)
            await bus.publish(arriving)
            async with asyncio.timeout(3):
                while not await bus.waiting(member):
                    await asyncio.sleep(0.01)
            assert await bus.fetch(member, timeout=1) == (arriving,)
            proceed.set()
            assert not await watcher

    asyncio.run(scenario())


def test_malformed_arrival_can_wake_the_receiver_without_poisoning_valid_work(leaf: str) -> None:
    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        topic = f"member.{member}"
        settings = composition.bus_settings()
        publisher = await nats.connect(leaf)
        try:
            async with connect(settings) as bus:
                await bus.subscribe(member, topic)
                await publisher.jetstream(domain=settings.domain).publish(f"bus.{topic}", b"[]")
                assert await bus.wait_for_inbox(member, timeout=3)
                (corrupt,) = await bus.pending_inbox_ids(member)
                assert corrupt.startswith("invalid-jetstream-")
                valid = envelope(topic)
                await bus.publish(valid)
                assert await bus.wait_for_inbox(member, timeout=3, after=frozenset({corrupt}))
                assert await bus.fetch(member, timeout=1) == (valid,)
                assert await bus.pending_inbox_ids(member) == ()
        finally:
            await publisher.close()

    asyncio.run(scenario())


def test_pending_ids_distinguish_replacement_at_constant_depth(leaf: str) -> None:
    del leaf

    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        topic = f"member.{member}.job"
        earlier, first, replacement = (envelope(topic) for _ in range(3))
        async with connect(composition.bus_settings()) as bus:
            witness = str(TypeID(prefix="member"))
            await bus.subscribe(witness, topic)
            await bus.publish(earlier)
            assert await bus.wait_for_inbox(witness, timeout=5)
            await bus.subscribe(member, topic)
            await bus.subscribe(member, f"member.{member}.>")
            await bus.publish(first)
            assert await bus.wait_for_inbox(member, timeout=5)
            assert await bus.pending_inbox_ids(member) == (first.id,)
            assert set(await bus.fetch(witness, timeout=1)) == {earlier, first}
            assert not await bus.wait_for_inbox(member, timeout=0.1, after=frozenset({first.id}))
            assert await bus.fetch(member, timeout=1) == (first,)
            await bus.publish(replacement)
            assert await bus.wait_for_inbox(member, timeout=5, after=frozenset({first.id}))
            assert await bus.pending_inbox_ids(member) == (replacement.id,)
            assert await bus.fetch(member, timeout=1) == (replacement,)
            assert await bus.pending_inbox_ids(member) == ()

    asyncio.run(scenario())


def test_receiver_receipts_remain_queryable_after_empty_redrain(leaf: str) -> None:
    del leaf

    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        other = str(TypeID(prefix="member"))
        topic = f"member.{member}"
        arriving = envelope(topic)
        settings = composition.bus_settings()
        async with connect(settings) as bus:
            await bus.subscribe(member, topic)
            await bus.subscribe(other, topic)
            await bus.publish(arriving)
            assert await bus.wait_for_inbox(member, timeout=5)
            assert await bus.receiver_acks(member) == {}
            assert await inbox.drain(member, bus=bus) == (arriving,)

        async with connect(settings) as bus:
            assert await inbox.drain(member, bus=bus) == ()
            assert await bus.receiver_acks(other) == {}
            status = await wake.status(member, bus=bus)
            ack = status["ack"]
            assert isinstance(ack, dict)
            receiver_acks = ack["receiver_acks"]
            assert isinstance(receiver_acks, dict)
            assert list(receiver_acks) == [arriving.id]
            timestamp = receiver_acks[arriving.id]
            assert isinstance(timestamp, str)
            assert datetime.fromisoformat(timestamp) >= arriving.sent_at

    asyncio.run(scenario())


def test_receiver_receipts_include_records_beyond_subject_listing_limit(
    leaf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    del leaf
    stream_info = JetStreamContext.stream_info

    async def limited_subject_list(
        context: JetStreamContext, name: str, subjects_filter: str | None = None
    ) -> StreamInfo:
        info = await stream_info(context, name, subjects_filter=subjects_filter)
        if subjects_filter and info.state.subjects:
            info.state.subjects = dict(list(info.state.subjects.items())[:1])
        return info

    async def scenario() -> None:
        member = str(TypeID(prefix="member"))
        topic = f"member.{member}"
        first, second = envelope(topic), envelope(topic)
        async with connect(composition.bus_settings()) as bus:
            await bus.subscribe(member, topic)
            await bus.publish(first)
            await bus.publish(second)
            assert await bus.wait_for_inbox(member, timeout=5)
            assert set(await inbox.drain(member, bus=bus)) == {first, second}
            monkeypatch.setattr(JetStreamContext, "stream_info", limited_subject_list)
            assert set(await bus.receiver_acks(member)) == {first.id, second.id}

    asyncio.run(scenario())
