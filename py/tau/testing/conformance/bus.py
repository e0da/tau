"""The bus port's conformance suite (TEP-0004): every driver and `FakeBus` must pass it.

Subclass `BusConformance` as `Test<Driver>Bus` with `open()`, an async context manager on a fresh,
empty bus; pytest collects the checks through the subclass. A driver may deliver a message some
time after it is published, so a check takes with a deadline, and proves a message did not
arrive by taking a later one it did: a member receives matching messages in publish order.
"""

from __future__ import annotations

import asyncio
import itertools
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime

from tau.contracts.bus import Bus, Envelope, Subscription

DEADLINE_S = 10.0
TIMEOUT_S = 0.5
_ids = itertools.count()


def envelope(topic: str, body: str = "") -> Envelope:
    """A message whose id sorts after every earlier one's."""
    return Envelope(
        id=f"msg_{time.time_ns():020d}_{next(_ids):06d}",
        topic=topic,
        publisher="publisher",
        sent_at=datetime.now(UTC),
        hops=0,
        body=body,
    )


async def take(
    bus: Bus,
    member: str,
    count: int,
    on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
) -> tuple[Envelope, ...]:
    """Fetch until `count` messages have arrived, failing at the deadline."""
    taken: tuple[Envelope, ...] = ()
    deadline = time.monotonic() + DEADLINE_S
    while len(taken) < count:
        assert time.monotonic() < deadline, f"{member} took {len(taken)} of {count}"
        taken += await bus.fetch(member, timeout=TIMEOUT_S, on_messages=on_messages)
    return taken


async def waiting(bus: Bus, member: str, count: int) -> None:
    """Wait until `count` messages wait for the member, failing at the deadline."""
    deadline = time.monotonic() + DEADLINE_S
    while await bus.waiting(member) < count:
        assert time.monotonic() < deadline, f"{count} messages never waited for {member}"
        await asyncio.sleep(0.05)


class BusConformance:
    def open(self) -> AbstractAsyncContextManager[Bus]:
        raise NotImplementedError

    def _check(self, check: Callable[[Bus], Awaitable[None]]) -> None:
        async def go() -> None:
            async with self.open() as bus:
                await check(bus)

        asyncio.run(go())

    def test_each_subscriber_takes_a_message_once(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            await bus.subscribe("beta", "t.a")
            sent = envelope("t.a", "hello")
            await bus.publish(sent)
            handled: list[tuple[Envelope, ...]] = []
            assert await take(bus, "alpha", 1, on_messages=handled.append) == (sent,)
            assert handled == [(sent,)]
            assert await take(bus, "beta", 1) == (sent,)
            assert await bus.fetch("alpha", timeout=TIMEOUT_S, on_messages=handled.append) == ()
            assert handled == [(sent,)]

        self._check(check)

    def test_a_pattern_matches_one_token_with_star_and_the_rest_with_gt(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.*")
            await bus.subscribe("beta", "t.>")
            bare, deep, shallow = envelope("t"), envelope("t.a.b"), envelope("t.a")
            await bus.publish(bare)
            await bus.publish(deep)
            await bus.publish(shallow)
            assert await take(bus, "alpha", 1) == (shallow,)
            assert await take(bus, "beta", 2) == (deep, shallow)

        self._check(check)

    def test_a_subscription_takes_only_what_is_published_after_it(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("witness", "t.a")
            early = envelope("t.a")
            await bus.publish(early)
            assert await take(bus, "witness", 1) == (early,)
            await bus.subscribe("alpha", "t.a")
            late = envelope("t.a")
            await bus.publish(late)
            assert await take(bus, "alpha", 1) == (late,)

        self._check(check)

    def test_a_member_takes_a_message_once_across_overlapping_subscriptions(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            await bus.subscribe("alpha", "t.*")
            sent, fence = envelope("t.a"), envelope("t.b")
            await bus.publish(sent)
            assert await take(bus, "alpha", 1) == (sent,)
            await bus.publish(fence)
            assert await take(bus, "alpha", 1) == (fence,)

        self._check(check)

    def test_an_unsubscribed_topic_delivers_nothing_more(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            await bus.subscribe("alpha", "t.b")
            await bus.subscribe("beta", "t.a")
            await bus.unsubscribe("alpha", "t.a")
            await bus.unsubscribe("alpha", "t.never")
            dropped, fence = envelope("t.a"), envelope("t.b")
            await bus.publish(dropped)
            await bus.publish(fence)
            assert await take(bus, "alpha", 1) == (fence,)
            assert await take(bus, "beta", 1) == (dropped,)

        self._check(check)

    def test_subscriptions_are_every_member_and_pattern_once(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            await bus.subscribe("alpha", "t.a")
            await bus.subscribe("beta", "t.*")
            await bus.subscribe("beta", "t.gone")
            await bus.unsubscribe("beta", "t.gone")
            assert sorted(await bus.subscriptions(), key=repr) == [
                Subscription(member="alpha", topic="t.a"),
                Subscription(member="beta", topic="t.*"),
            ]

        self._check(check)

    def test_subscribing_again_keeps_what_is_waiting(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            sent = envelope("t.a")
            await bus.publish(sent)
            await waiting(bus, "alpha", 1)
            await bus.subscribe("alpha", "t.a")
            assert await take(bus, "alpha", 1) == (sent,)

        self._check(check)

    def test_a_member_takes_messages_oldest_first(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            await bus.subscribe("alpha", "t.b")
            first, second = envelope("t.b"), envelope("t.a")
            await bus.publish(first)
            await bus.publish(second)
            assert await take(bus, "alpha", 2) == (first, second)

        self._check(check)

    def test_waiting_counts_what_a_member_has_not_taken(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            await bus.subscribe("beta", "t.a")
            await bus.publish(envelope("t.a"))
            await bus.publish(envelope("t.a"))
            await waiting(bus, "alpha", 2)
            await waiting(bus, "beta", 2)
            await take(bus, "alpha", 2)
            assert (await bus.waiting("alpha"), await bus.waiting("beta")) == (0, 2)

        self._check(check)

    def test_a_failing_handler_leaves_its_messages_to_take_again(self) -> None:
        handled: list[tuple[Envelope, ...]] = []

        def fail(envelopes: tuple[Envelope, ...]) -> None:
            handled.append(envelopes)
            raise RuntimeError("handler failed")

        async def check(bus: Bus) -> None:
            await bus.subscribe("alpha", "t.a")
            sent = envelope("t.a")
            await bus.publish(sent)
            deadline = time.monotonic() + DEADLINE_S
            failed = False
            while not failed:
                assert time.monotonic() < deadline, "the handler never ran"
                try:
                    await bus.fetch("alpha", timeout=TIMEOUT_S, on_messages=fail)
                except RuntimeError:
                    failed = True
            assert handled == [(sent,)]
            assert await take(bus, "alpha", 1) == (sent,)

        self._check(check)

    def test_a_label_has_one_holder_until_released(self) -> None:
        async def check(bus: Bus) -> None:
            assert await bus.claim_label("builder", "alpha") is None
            assert await bus.claim_label("builder", "alpha") is None
            assert await bus.claim_label("builder", "beta") == "alpha"
            assert await bus.claim_label("reviewer", "beta") is None
            await bus.release_labels("alpha")
            assert await bus.claim_label("builder", "gamma") is None
            assert await bus.claim_label("reviewer", "gamma") == "beta"

        self._check(check)

    def test_releasing_labels_on_a_bus_with_none_is_a_no_op(self) -> None:
        async def check(bus: Bus) -> None:
            await bus.release_labels("alpha")
            assert await bus.claim_label("builder", "beta") is None

        self._check(check)

    def test_state_is_compare_and_set_on_its_revision(self) -> None:
        async def check(bus: Bus) -> None:
            assert await bus.state_get("k") == (None, 0)
            assert await bus.state_put("k", b"one", 0)
            assert not await bus.state_put("k", b"other", 0)
            value, revision = await bus.state_get("k")
            assert value == b"one"
            assert revision > 0
            assert await bus.state_put("k", b"two", revision)
            assert not await bus.state_put("k", b"stale", revision)
            value, later = await bus.state_get("k")
            assert (value, later > revision) == (b"two", True)
            assert await bus.state_get("j") == (None, 0)
            assert not await bus.state_put("j", b"ahead", later + 1)
            assert await bus.state_put("j", b"other key", 0)
            assert (await bus.state_get("k"))[0] == b"two"
            assert (await bus.state_get("j"))[0] == b"other key"

        self._check(check)

    def test_state_revisions_since_lists_each_write_after_a_revision(self) -> None:
        async def check(bus: Bus) -> None:
            assert await bus.state_revisions_since(0) == ()
            first = await bus.state_put("k", b"one", 0)
            assert first is not None
            second = await bus.state_put("j", b"two", 0)
            assert second is not None
            third = await bus.state_put("k", b"three", first)
            assert third is not None
            assert await bus.state_revisions_since(0) == (
                ("k", b"one", first),
                ("j", b"two", second),
                ("k", b"three", third),
            )
            assert await bus.state_revisions_since(second) == (("k", b"three", third),)
            assert await bus.state_revisions_since(third) == ()

        self._check(check)

    def test_the_state_watermark_advances_by_compare_and_set(self) -> None:
        async def check(bus: Bus) -> None:
            first, stale, second = 5, 9, 7
            assert await bus.state_watermark_get() == (0, 0)
            await bus.state_watermark_advance(first, 0)
            watermark, revision = await bus.state_watermark_get()
            assert watermark == first
            await bus.state_watermark_advance(stale, 0)
            assert await bus.state_watermark_get() == (first, revision)
            await bus.state_watermark_advance(second, revision)
            assert (await bus.state_watermark_get())[0] == second

        self._check(check)
