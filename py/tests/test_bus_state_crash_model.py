"""Hypothesis crash-point model & localhost NATS tests for state.update (audit item 3)."""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Generator, Iterator

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from typeid import TypeID

from tau import composition
from tau.adapters import env
from tau.adapters.bus import nats as bus_nats
from tau.composition import actions
from tau.contracts.bus import BusError, Envelope
from tau.domain.bus import state_event_id
from tests.test_bus_conformance_model import _LocalNatsCluster  # pyright: ignore[reportPrivateUsage]

_cluster_ref: list[_LocalNatsCluster] = []
_seq: list[int] = [0]


def _cluster() -> _LocalNatsCluster:
    if not _cluster_ref:
        _cluster_ref.append(_LocalNatsCluster())
    return _cluster_ref[0]


@pytest.fixture(scope="module", autouse=True)
def _teardown() -> Iterator[None]:
    yield
    if _cluster_ref:
        _cluster_ref.pop().close()


@contextlib.contextmanager
def _crash_on_publish() -> Generator[None]:
    """Fault-inject a crash right after KV state_put (before NATS publish completes)."""
    orig = bus_nats.NatsBus.publish

    async def boom(
        self: bus_nats.NatsBus, envelope: Envelope, *, transport_id: str | None = None
    ) -> None:
        del self, envelope, transport_id
        raise RuntimeError("simulated crash after KV write")

    bus_nats.NatsBus.publish = boom  # type: ignore[method-assign]
    try:
        yield
    finally:
        bus_nats.NatsBus.publish = orig  # type: ignore[method-assign]


def test_set_state_crash_window_recovers_via_watch_and_drain_and_bounds_retries() -> None:
    """Crash after state_put + subsequent write both deliver via watch/drain without sync_state."""
    cluster = _cluster()
    member = str(TypeID("member"))
    key = "crash.window"

    with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
        actions.bus_subscription_create(member, f"state.{key}")
        with _crash_on_publish(), pytest.raises(RuntimeError, match="simulated crash"):
            actions.bus_state_update(member, key, '{"a":1}')
        assert actions.bus_state_get(key) == '{"a":1}'

        # A second write lands before anyone drains; rev 1 must still be recovered from KV history.
        assert actions.bus_state_update(member, key, '{"a":2}') is True
        assert actions.bus_inbox_watch(member, timeout_s=2.0, poll_s=0.1) is True

        received: list[Envelope] = []
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and len(received) < 2:
            received.extend(actions.bus_inbox_drain(member, wait_s=0.2))
        bodies = [e.body for e in received]
        assert '{"a":1}' in bodies
        assert '{"a":2}' in bodies
        assert len({e.revision for e in received}) == len(received)
        for item in received:
            assert item.revision is not None
            assert item.id == state_event_id(key, item.revision)
            assert item.publisher == member
        assert actions.bus_inbox_drain(member, wait_s=0.2) == ()

        with pytest.raises(BusError, match="CAS retries"):
            actions.bus_state_update(member, key, '{"a":3}', max_retries=0)


def test_state_reconcile_watermark_scales_and_does_not_republish() -> None:
    """Watermark reconcile uses one consumer for many keys and does not republish on repeat."""
    import asyncio

    cluster = _cluster()
    member = str(TypeID("member"))

    async def bulk_put() -> None:
        async with bus_nats.connect(composition.bus_settings()) as nb:
            for i in range(250):
                await nb.state_put(f"bulk.k{i}", b'{"by":"alice","value":{"i":1}}', 0)

    async def bus_last_seq() -> int:
        async with bus_nats.connect(composition.bus_settings()) as nb:
            return (await nb._hub.stream_info("BUS")).state.last_seq  # pyright: ignore[reportPrivateUsage]

    async def read_watermark() -> int:
        async with bus_nats.connect(composition.bus_settings()) as nb:
            kv = await nb._bucket("bus_state_meta")  # pyright: ignore[reportPrivateUsage]
            try:
                entry = await kv.get("watermark")
                return int((entry.value or b"0").decode())
            except Exception:
                return 0

    revisions_calls = 0
    orig_revisions = bus_nats.NatsBus.state_revisions_since

    async def counting_revisions(
        self: bus_nats.NatsBus, *args: object, **kwargs: object
    ) -> list[tuple[str, bytes, int]]:
        nonlocal revisions_calls
        revisions_calls += 1
        return await orig_revisions(self, *args, **kwargs)  # type: ignore[arg-type]

    publish_calls = 0
    orig_publish = bus_nats.NatsBus.publish

    async def counting_publish(self: bus_nats.NatsBus, *args: object, **kwargs: object) -> None:
        nonlocal publish_calls
        publish_calls += 1
        await orig_publish(self, *args, **kwargs)  # type: ignore[arg-type]

    with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
        asyncio.run(bulk_put())
        bus_nats.NatsBus.state_revisions_since = counting_revisions  # type: ignore[method-assign]
        try:
            actions.bus_inbox_drain(member, wait_s=0.1)
        finally:
            bus_nats.NatsBus.state_revisions_since = orig_revisions  # type: ignore[method-assign]
        wm = asyncio.run(read_watermark())
        seq1 = asyncio.run(bus_last_seq())
        # Repeated drains past watermark must not call publish at all.
        bus_nats.NatsBus.publish = counting_publish  # type: ignore[method-assign]
        try:
            actions.bus_inbox_drain(member, wait_s=0.1)
            actions.bus_inbox_drain(member, wait_s=0.1)
        finally:
            bus_nats.NatsBus.publish = orig_publish  # type: ignore[method-assign]
        seq2 = asyncio.run(bus_last_seq())
    assert revisions_calls == 1
    assert wm >= 250
    assert publish_calls == 0
    assert seq2 == seq1


class StateCrashMachine(RuleBasedStateMachine):
    """Models state.update, crash after KV write, and recovery strictly through drain/watch."""

    def __init__(self) -> None:
        super().__init__()
        _seq[0] += 1
        self.cluster = _cluster()
        self.member = str(TypeID("member"))
        self.key = f"sm.{_seq[0]}"
        self.seen_bodies: list[str] = []
        self.seen_revisions: list[int] = []
        self.duplicates: list[int] = []
        self.written_bodies: set[str] = set()
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            actions.bus_subscription_create(self.member, f"state.{self.key}")

    @rule(val=st.integers(min_value=1, max_value=5), crash=st.booleans())
    def update_state(self, val: int, crash: bool) -> None:
        patch = json.dumps({"v": val}, separators=(",", ":"))
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            before = actions.bus_state_get(self.key)
            if crash:
                with _crash_on_publish(), contextlib.suppress(RuntimeError):
                    actions.bus_state_update(self.member, self.key, patch)
            else:
                actions.bus_state_update(self.member, self.key, patch)
            after = actions.bus_state_get(self.key)
            if after is not None and after != before:
                self.written_bodies.add(after)

    @rule()
    def drain(self) -> None:
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            batch = actions.bus_inbox_drain(self.member, wait_s=0.15)
        for item in batch:
            assert item.revision is not None
            assert item.id == state_event_id(self.key, item.revision)
            if item.revision in self.seen_revisions:
                self.duplicates.append(item.revision)
            self.seen_revisions.append(item.revision)
            self.seen_bodies.append(item.body)

    @invariant()
    def no_duplicate_revisions(self) -> None:
        assert not self.duplicates, f"duplicate revisions: {self.duplicates}"

    def teardown(self) -> None:
        if not self.written_bodies:
            return
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and not self.written_bodies.issubset(self.seen_bodies):
            self.drain()
        assert not self.duplicates
        assert self.written_bodies.issubset(self.seen_bodies)


StateCrashMachine.TestCase.settings = settings(
    max_examples=6, stateful_step_count=6, derandomize=True, deadline=None
)
TestStateCrashMachine = StateCrashMachine.TestCase


def test_late_subscriber_drains_the_state_value_not_the_stored_wrapper() -> None:
    cluster = _cluster()
    writer, late = str(TypeID("member")), str(TypeID("member"))
    key = "late.sub"

    with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
        assert actions.bus_state_update(writer, key, '{"a":1}') is True
        actions.bus_member_join(late, None)
        actions.bus_subscription_create(late, f"state.{key}")
        received: list[Envelope] = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            received.extend(actions.bus_inbox_drain(late, wait_s=0.2))
        assert received
        assert {e.body for e in received} == {'{"a":1}'}
