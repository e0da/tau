"""Hypothesis stateful conformance model driving the real NatsBus adapter (model-0007)."""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import free_port, serve, wait_for_leaf_ready, write_server_configs
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule
from nats.js.api import DiscardPolicy
from typeid import TypeID

import tau.adapters.bus.nats as bus_nats
from tau.adapters import env
from tau.adapters.bus.nats import PREFIX, BusSettings, NatsBus, connect
from tau.composition import actions
from tau.contracts.bus import BusError, Envelope
from tau.domain.bus import new_message_id, subject_matches, validate_retention

pytestmark = pytest.mark.conformance


_TEST_LEASE_S = 0.3
_TEST_ACK_WAIT_S = 0.5
_RECOVERY_DEADLINE_S = 2.5


async def _poll_until_deadline(timeout: float) -> AsyncIterator[None]:
    deadline = time.monotonic() + timeout
    delay = 0.005
    while time.monotonic() < deadline:
        yield
        await asyncio.sleep(delay)
        delay = min(2 * delay, 0.025)


async def _wait_for_pending(bus: NatsBus, member: str, count: int, timeout: float) -> None:
    async for _ in _poll_until_deadline(timeout):
        if await bus.waiting(member) >= count:
            return


class _LocalNatsCluster:
    """Shared throwaway localhost hub + leaf for fast stateful conformance testing."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        leaf_link, leaf_port = free_port(), free_port()
        self._hub_conf, leaf_conf = write_server_configs(
            root, leaf_port=leaf_port, link_port=leaf_link
        )
        # Reconnect before JetStream tries to recreate its source consumer on hub startup.
        leaf_conf.write_text(
            leaf_conf.read_text().replace("leafnodes {", "leafnodes { reconnect: 10ms, ", 1)
        )
        self._hub = serve(self._hub_conf)
        self.hub_up = True
        self._leaf = serve(leaf_conf)
        self.url = f"nats://127.0.0.1:{leaf_port}"
        self.settings = BusSettings(
            url=self.url,
            user="",
            password="",
            domain="t1",
            hub_domain="hub",
            hub_timeout=0.3,
        )
        asyncio.run(wait_for_leaf_ready(self.url))

    def stop_hub(self) -> None:
        if not self.hub_up:
            return
        self._hub.terminate()
        self._hub.wait(timeout=10)
        self.hub_up = False

    def start_hub(self) -> None:
        if self.hub_up:
            return
        self._hub = serve(self._hub_conf)
        self.hub_up = True

        async def wait_for_hub() -> None:
            await wait_for_leaf_ready(self.url, timeout_s=20)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                async with connect(self.settings) as nb:
                    if nb._hub_ensured:  # pyright: ignore[reportPrivateUsage]
                        return
                await asyncio.sleep(0.025)
            raise RuntimeError("NATS hub stream and KV did not become ready")

        asyncio.run(wait_for_hub())

    def close(self) -> None:
        self._leaf.terminate()
        self._leaf.wait(timeout=10)
        if self.hub_up:
            self._hub.terminate()
            self._hub.wait(timeout=10)
        self._tmp.cleanup()


_cluster_ref: list[_LocalNatsCluster] = []
_run_seq: list[int] = [0]


def _cluster() -> _LocalNatsCluster:
    if not _cluster_ref:
        _cluster_ref.append(_LocalNatsCluster())
    return _cluster_ref[0]


@pytest.fixture(scope="module", autouse=True)
def _teardown_cluster() -> Iterator[None]:
    yield
    if _cluster_ref:
        _cluster_ref.pop().close()


class RealBusConformance(RuleBasedStateMachine):
    """Drives the real NatsBus adapter on localhost NATS against model-0007 invariants."""

    def __init__(self) -> None:
        super().__init__()
        _run_seq[0] += 1
        self.cluster = _cluster()
        self.hub_restarted = False
        self.member = str(TypeID("member"))
        self.prefix = f"c{_run_seq[0]}."
        self.patterns: set[str] = set()
        self._orig_lease = bus_nats._LEASE_S  # pyright: ignore[reportPrivateUsage]
        bus_nats._LEASE_S = _TEST_LEASE_S  # pyright: ignore[reportPrivateUsage]
        self.model: dict[str, list[int]] = {}
        self.has_poison = False

    def _run[T](self, coro_fn: Callable[[], Coroutine[object, object, T]]) -> T:
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            return asyncio.run(coro_fn())

    @initialize()
    def init_overlapping_subscriptions(self) -> None:
        """Start every example with overlapping subscriptions so dedupe & crash rules fire."""
        if not self.cluster.hub_up:
            self.cluster.start_hub()
        for suffix in ("a", "*"):
            topic = f"{self.prefix}{suffix}"

            async def go(t: str = topic) -> None:
                async with connect(self.cluster.settings) as nb:
                    await nb.subscribe(self.member, t, ack_wait=_TEST_ACK_WAIT_S)

            self._run(go)
            self.patterns.add(topic)
        self.publish("a")
        if _run_seq[0] == 2:
            self.hub_down()
            self.publish("b")

    @precondition(lambda self: self.cluster.hub_up)
    @rule(suffix=st.sampled_from(["a", "b", "*"]))
    def subscribe(self, suffix: str) -> None:
        topic = f"{self.prefix}{suffix}"

        async def go() -> None:
            async with connect(self.cluster.settings) as nb:
                await nb.subscribe(self.member, topic, ack_wait=_TEST_ACK_WAIT_S)

        self._run(go)
        self.patterns.add(topic)

    @rule(suffix=st.sampled_from(["a", "b"]))
    def publish(self, suffix: str) -> None:
        topic = f"{self.prefix}{suffix}"
        msg = Envelope(new_message_id(), topic, self.member, datetime.now(tz=UTC), 0, suffix)

        async def go() -> None:
            async with connect(self.cluster.settings) as nb:
                await nb.publish(msg)

        self._run(go)
        expected = int(any(subject_matches(p, topic) for p in self.patterns))
        self.model[msg.id] = [expected, 0, 0]

    @rule()
    def publish_poison(self) -> None:
        topic = f"{self.prefix}a"

        async def go() -> None:
            async with connect(self.cluster.settings) as nb:
                await nb._leaf.publish(f"{PREFIX}{topic}", b"not-json")  # pyright: ignore[reportPrivateUsage]

        self._run(go)
        if any(subject_matches(p, topic) for p in self.patterns):
            self.has_poison = True

    def _record_delivered(self, envs: list[Envelope]) -> None:
        for item in envs:
            assert item.id in self.model, f"phantom message: {item.id}"
            self.model[item.id][1] += 1
            self.model[item.id][2] = 1

    def _unacked_expected(self) -> set[str]:
        return {mid for mid, row in self.model.items() if row[0] == 1 and row[2] == 0}

    @rule()
    def concurrent_fetch(self) -> None:
        async def go() -> list[Envelope]:
            async with (
                connect(self.cluster.settings) as nb1,
                connect(self.cluster.settings) as nb2,
            ):
                r1, r2 = await asyncio.gather(
                    nb1.fetch(self.member, timeout=0.15),
                    nb2.fetch(self.member, timeout=0.15),
                )
                return [*r1, *r2]

        self._record_delivered(self._run(go))
        self.has_poison = False

    @rule()
    def failing_fetch(self) -> None:
        def boom(_envs: tuple[Envelope, ...]) -> None:
            raise RuntimeError("caller failed")

        async def go() -> None:
            async with connect(self.cluster.settings) as nb:
                with contextlib.suppress(RuntimeError):
                    await nb.fetch(self.member, timeout=0.15, on_messages=boom)

        self._run(go)

    @rule()
    def crash_after_claim(self) -> None:
        if not self.patterns:
            return
        child_code = (
            "import os\n"
            "import tau.adapters.bus.nats as bus_nats\n"
            "from tau.adapters import env\n"
            "from tau.composition import actions\n"
            f"bus_nats._LEASE_S = {_TEST_LEASE_S}\n"
            f"with env.scope({{'TAU_BUS_URL': {self.cluster.url!r}, 'TAU_BUS_DOMAIN': 't1'}}):\n"
            f"    actions.bus_inbox_drain({self.member!r}, wait_s=0.15,"
            " on_messages=lambda _m: os._exit(9))\n"
        )
        subprocess.run([sys.executable, "-c", child_code], check=False)
        if self._unacked_expected():
            with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
                assert actions.bus_inbox_watch(self.member, timeout_s=0.35, poll_s=0.05) is True, (
                    "watch() returned False while crashed-claim message is unacked"
                )

    @rule()
    def watch_check(self) -> None:
        if not self.patterns or self.has_poison:
            return
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            got = actions.bus_inbox_watch(self.member, timeout_s=0.25, poll_s=0.05)
        if self._unacked_expected():
            assert got is True, "watch() returned False with unacked expected messages"
        else:
            assert got is False, "watch() returned True with no pending messages"

    @precondition(lambda self: self.cluster.hub_up)
    @rule()
    def hub_down(self) -> None:
        self.hub_restarted = True
        self.cluster.stop_hub()

    @precondition(lambda self: not self.cluster.hub_up)
    @rule()
    def hub_recover(self) -> None:
        self.cluster.start_hub()

    @invariant()
    def at_most_once_per_member(self) -> None:
        dups = [mid for mid, row in self.model.items() if row[1] > 1]
        assert not dups, f"duplicate deliveries: {dups}"

    @invariant()
    def acked_messages_are_delivered(self) -> None:
        for mid, row in self.model.items():
            if row[2] == 1:
                assert row[1] == 1, f"acked message {mid} delivered {row[1]} times"

    async def _drain_all(self) -> tuple[list[Envelope], int]:
        collected: list[Envelope] = []
        async with connect(self.cluster.settings) as nb:
            wait_s = 50.0 if self.hub_restarted else _RECOVERY_DEADLINE_S
            async for _ in _poll_until_deadline(wait_s):
                collected.extend(await nb.fetch(self.member, timeout=0.15))
                got_ids = {e.id for e in collected}
                if self._unacked_expected() <= got_ids and await nb.waiting(self.member) == 0:
                    break
            return collected, await nb.waiting(self.member)

    def teardown(self) -> None:
        """Final drain within recovery deadline: every expected message delivered once."""
        try:
            if not self.cluster.hub_up:
                self.cluster.start_hub()
            if not self.patterns:
                return
            final_batch, remaining = self._run(self._drain_all)
            self._record_delivered(final_batch)
            self.at_most_once_per_member()
            missing = self._unacked_expected()
            assert not missing, f"lost expected messages: {missing}"
            assert remaining == 0, f"expected 0 remaining, got {remaining}"
        finally:
            bus_nats._LEASE_S = self._orig_lease  # pyright: ignore[reportPrivateUsage]
            if self.hub_restarted and _cluster_ref:
                _cluster_ref.pop().close()


settings.register_profile(
    "ci", max_examples=4, stateful_step_count=5, derandomize=True, deadline=None
)
settings.register_profile(
    "nightly", max_examples=20, stateful_step_count=12, derandomize=False, deadline=None
)
_MODEL_PROFILE = env.get_env("TAU_MODEL_PROFILE") or "ci"
RealBusConformance.TestCase.settings = settings.get_profile(_MODEL_PROFILE)
TestRealBusConformance = RealBusConformance.TestCase


def test_offline_publish_recovers_when_hub_returns() -> None:
    """With hub stopped: leaf stream is ensured locally, publish works, and hub catches up."""
    cluster = _LocalNatsCluster()
    member = str(TypeID("member"))
    topic = "offline.b3"
    msg = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "hello-offline")

    async def pub_offline() -> None:
        async with connect(cluster.settings) as nb:
            await nb.publish(msg)

    async def wait_hub_sourced() -> bool:
        async with connect(cluster.settings) as nb:
            async for _ in _poll_until_deadline(20.0):
                info = await nb._hub.stream_info("BUS")  # pyright: ignore[reportPrivateUsage]
                if any(
                    s.name == "BUS_t1" and s.active is not None and s.active >= 0 and s.lag == 0
                    for s in info.sources or []
                ):
                    return True
            return False

    try:
        cluster.stop_hub()
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            asyncio.run(pub_offline())
            cluster.start_hub()
            assert asyncio.run(wait_hub_sourced()) is True
    finally:
        cluster.close()


def test_offline_hub_down_publish_fetch_recover_delivers_all() -> None:
    """Deterministic hub-down contract: subscribe, stop hub, publish, fetch=(), restart, deliver."""
    cluster = _LocalNatsCluster()
    member = str(TypeID("member"))
    topic = "offline.det.a"
    msg = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "det-offline")

    async def sub_online() -> None:
        async with connect(cluster.settings) as nb:
            await nb.subscribe(member, topic, ack_wait=0.3)

    async def pub_and_fetch_offline() -> tuple[Envelope, ...]:
        async with connect(cluster.settings) as nb:
            await nb.publish(msg)
            return await nb.fetch(member, timeout=0.15)

    async def drain_after_recover() -> list[Envelope]:
        collected: list[Envelope] = []
        async with connect(cluster.settings) as nb:
            async for _ in _poll_until_deadline(50.0):
                collected.extend(await nb.fetch(member, timeout=0.15))
                if any(e.id == msg.id for e in collected) and await nb.waiting(member) == 0:
                    return collected
        return collected

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            asyncio.run(sub_online())
            cluster.stop_hub()
            assert asyncio.run(pub_and_fetch_offline()) == ()
            cluster.start_hub()
            delivered = asyncio.run(drain_after_recover())
            assert [e.id for e in delivered] == [msg.id]
    finally:
        cluster.close()


@pytest.mark.skip(
    reason=(
        "current limit / design question: consumers and bus_seen live on the hub, "
        "so offline drain is not promised by model-0007"
    )
)
def test_offline_drain_design_question() -> None:
    """Placeholder documenting that offline drain requires hub-independent consumers."""


@given(
    max_bytes=st.integers(min_value=-10, max_value=1024),
    max_msgs=st.integers(min_value=-10, max_value=1024),
)
def test_retention_invariant_positive_bounds(max_bytes: int, max_msgs: int) -> None:
    """Stream bounds must be positive; streams never age out."""
    if max_bytes <= 0 or max_msgs <= 0:
        with pytest.raises(ValueError):
            validate_retention(max_bytes=max_bytes, max_msgs=max_msgs)
    else:
        validate_retention(max_bytes=max_bytes, max_msgs=max_msgs)


def test_stream_retention_limits_enforced_on_leaf_and_hub() -> None:
    """DiscardPolicy.NEW raises BusError when full; no max_age; bus_seen has 7-day TTL."""
    from tau.adapters.config import load_config
    from tau.contracts.bus import BusError

    # Non-bus commands can still load config even if a bus retention key is invalid.
    bad_cfg = load_config({"bus": {"max_msgs": -1}})
    assert int(bad_cfg.get("bus.max_msgs")) == -1

    cluster = _LocalNatsCluster()
    short_settings = BusSettings(
        url=cluster.url,
        user="",
        password="",
        domain="t1",
        hub_domain="hub",
        max_bytes=4096,
        max_msgs=2,
    )
    updated_settings = BusSettings(
        url=cluster.url,
        user="",
        password="",
        domain="t1",
        hub_domain="hub",
        max_bytes=8192,
        max_msgs=4,
    )

    async def check_initial() -> None:
        async with connect(short_settings) as nb:
            leaf_info = await nb._leaf.stream_info("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            hub_info = await nb._hub.stream_info("BUS")  # pyright: ignore[reportPrivateUsage]
            assert leaf_info.config.discard == DiscardPolicy.NEW
            assert hub_info.config.discard == DiscardPolicy.NEW
            assert leaf_info.config.max_age == 0.0
            await nb.fetch("m1", timeout=0.1)
            seen_info = await nb._hub.stream_info("KV_bus_seen")  # pyright: ignore[reportPrivateUsage]
            assert seen_info.config.max_age == 7 * 24 * 3600

    async def check_offline_full() -> None:
        async with connect(short_settings) as nb_off:
            for i in range(2):
                msg = Envelope(
                    new_message_id(), "ret.t", "m1", datetime.now(tz=UTC), 0, f"payload-{i}"
                )
                await nb_off.publish(msg)
            with pytest.raises(BusError, match="BUS_t1"):
                await nb_off.publish(
                    Envelope(new_message_id(), "ret.t", "m1", datetime.now(tz=UTC), 0, "overflow")
                )
            leaf_off = await nb_off._leaf.stream_info("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            assert leaf_off.state.messages == 2

    async def check_updated() -> None:
        async with connect(updated_settings) as nb2:
            leaf_info2 = await nb2._leaf.stream_info("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            hub_info2 = await nb2._hub.stream_info("BUS")  # pyright: ignore[reportPrivateUsage]
            assert leaf_info2.config.max_msgs == 4
            assert leaf_info2.config.max_bytes == 8192
            assert hub_info2.config.max_msgs == 4

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            asyncio.run(check_initial())
            cluster.stop_hub()
            asyncio.run(check_offline_full())
            cluster.start_hub()
            asyncio.run(check_updated())
    finally:
        cluster.close()


def test_publish_and_ack_past_max_msgs_offline_headroom_and_no_double_delivery() -> None:
    """Acked msgs reclaim past max_msgs, leave offline headroom, and never double-deliver."""
    cluster = _LocalNatsCluster()
    small = BusSettings(
        url=cluster.url,
        user="",
        password="",
        domain="t1",
        hub_domain="hub",
        max_bytes=8192,
        max_msgs=3,
    )
    member = str(TypeID("member"))

    async def online_phase() -> tuple[list[str], list[str]]:
        received: list[str] = []
        overlap_seen: list[str] = []
        async with connect(small) as nb:
            await nb.subscribe(member, "ret.loop")
            for i in range(6):
                await nb.publish(
                    Envelope(
                        new_message_id(), "ret.loop", member, datetime.now(tz=UTC), 0, f"m-{i}"
                    )
                )
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and len(received) <= i:
                    received.extend(e.body for e in await nb.fetch(member, timeout=0.15))

            # Overlapping subscriptions (room.d + room.*) with concurrent fetches deliver once.
            m2 = str(TypeID("member"))
            await nb.subscribe(m2, "room.d")
            await nb.subscribe(m2, "room.*")
            for i in range(3):
                await nb.publish(
                    Envelope(new_message_id(), "room.d", m2, datetime.now(tz=UTC), 0, f"o-{i}")
                )
            await _wait_for_pending(nb, m2, 6, 2.0)
            b1, b2 = await asyncio.gather(nb.fetch(m2, timeout=0.2), nb.fetch(m2, timeout=0.2))
            overlap_seen.extend(e.body for e in (*b1, *b2))
        return received, overlap_seen

    async def offline_phase() -> int:
        async with connect(small) as nb:
            for i in range(3):
                await nb.publish(
                    Envelope(
                        new_message_id(), "ret.loop", member, datetime.now(tz=UTC), 0, f"off-{i}"
                    )
                )
            return (await nb._leaf.stream_info("BUS_t1")).state.messages  # pyright: ignore[reportPrivateUsage]

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            received, overlap_seen = asyncio.run(online_phase())
            cluster.stop_hub()
            offline_stored = asyncio.run(offline_phase())
    finally:
        cluster.close()
    assert received == [f"m-{i}" for i in range(6)]
    assert sorted(overlap_seen) == [f"o-{i}" for i in range(3)]
    assert offline_stored == 3


def test_reclaim_sourced_leaf_never_purges_concurrent_publish() -> None:
    """A publish arriving between stream_info calls must never be purged from the leaf."""
    cluster = _LocalNatsCluster()
    member = str(TypeID("member"))
    topic = "ret.race"

    async def scenario() -> int:
        async with connect(cluster.settings) as nb:
            await nb.subscribe(member, topic)
            await nb.publish(
                Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "m1")
            )
            await _wait_for_pending(nb, member, 1, 3.0)

            orig_hub_info = nb._hub.stream_info  # pyright: ignore[reportPrivateUsage]
            injected = False

            async def racing_hub_info(name: str, **kw: object) -> object:
                nonlocal injected
                res = await orig_hub_info(name, **kw)  # type: ignore[arg-type]
                if not injected and name == "BUS":
                    injected = True
                    # Publish m2 right after hub_info returns (before leaf_info if order is wrong).
                    await nb._leaf.publish(  # pyright: ignore[reportPrivateUsage]
                        f"{PREFIX}{topic}",
                        Envelope(
                            new_message_id(), topic, member, datetime.now(tz=UTC), 0, "m2"
                        ).encode(),
                    )
                return res

            nb._hub.stream_info = racing_hub_info  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            try:
                await nb._reclaim_sourced_leaf("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            finally:
                nb._hub.stream_info = orig_hub_info  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            return (await nb._leaf.stream_info("BUS_t1")).state.messages  # pyright: ignore[reportPrivateUsage]

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            remaining_on_leaf = asyncio.run(scenario())
    finally:
        cluster.close()
    assert remaining_on_leaf >= 1


def test_recreate_leaf_never_purges_unsourced_messages() -> None:
    """Recreating a leaf stream restarts seq at 1; stale bus_leaf_acked must not purge new msgs."""
    cluster = _LocalNatsCluster()
    member = str(TypeID("member"))
    topic = "ret.recreate"

    async def scenario() -> int:
        async with connect(cluster.settings) as nb:
            await nb.subscribe(member, topic)
            for i in range(5):
                await nb.publish(
                    Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, f"old-{i}")
                )
            await _wait_for_pending(nb, member, 5, 3.0)
            await nb.fetch(member, timeout=0.5)

            # Recreate the leaf stream (sequences restart at 1) without hub sourcing the new msgs.
            hub_info = await nb._hub.stream_info("BUS")  # pyright: ignore[reportPrivateUsage]
            hub_info.config.sources = []
            await nb._hub.update_stream(hub_info.config)  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
            await nb._leaf.delete_stream("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            await nb._leaf.add_stream(  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
                name="BUS_t1",
                subjects=[f"{PREFIX}>"],
                max_msgs=50,
            )

            for i in range(2):
                await nb.publish(
                    Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, f"new-{i}")
                )
            await nb._reclaim_sourced_leaf("BUS_t1", force=True)  # pyright: ignore[reportPrivateUsage]
            return (await nb._leaf.stream_info("BUS_t1")).state.messages  # pyright: ignore[reportPrivateUsage]

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            remaining = asyncio.run(scenario())
    finally:
        cluster.close()
    assert remaining == 2


def test_recreate_leaf_clock_skew_never_purges_unsourced_messages() -> None:
    """Hub clock ahead of leaf clock must not let an old-leaf hub msg purge a recreated leaf."""
    from datetime import timedelta

    cluster = _LocalNatsCluster()
    member = str(TypeID("member"))
    topic = "ret.skew"

    async def scenario() -> int:
        async with connect(cluster.settings) as nb:
            await nb.subscribe(member, topic)
            for i in range(5):
                await nb.publish(
                    Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, f"old-{i}")
                )
            await _wait_for_pending(nb, member, 5, 3.0)

            # Recreate leaf without hub sourcing new messages; old messages remain on HUB_STREAM.
            hub_info = await nb._hub.stream_info("BUS")  # pyright: ignore[reportPrivateUsage]
            hub_info.config.sources = []
            await nb._hub.update_stream(hub_info.config)  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
            await nb._leaf.delete_stream("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            await nb._leaf.add_stream(  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
                name="BUS_t1",
                subjects=[f"{PREFIX}>"],
                max_msgs=50,
            )

            for i in range(2):
                await nb.publish(
                    Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, f"new-{i}")
                )

            # Simulate hub clock running 1 hour ahead of leaf clock.
            orig_get_msg = nb._hub.get_msg  # pyright: ignore[reportPrivateUsage]

            async def skewed_get_msg(stream: str, seq: int | None = None, **kw: object) -> object:
                msg = await orig_get_msg(stream, seq=seq, **kw)  # type: ignore[arg-type]
                if msg.time is not None:
                    msg.time = msg.time + timedelta(hours=1)
                return msg

            nb._hub.get_msg = skewed_get_msg  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            try:
                await nb._reclaim_sourced_leaf("BUS_t1", force=True)  # pyright: ignore[reportPrivateUsage]
            finally:
                nb._hub.get_msg = orig_get_msg  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            return (await nb._leaf.stream_info("BUS_t1")).state.messages  # pyright: ignore[reportPrivateUsage]

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            remaining = asyncio.run(scenario())
    finally:
        cluster.close()
    assert remaining == 2


def test_three_by_forty_cycles_and_offline_thirty_after_reclaim() -> None:
    """3x40 publish+drain cycles against max_msgs=50 deliver all 120; 30 offline publishes fit."""
    cluster = _LocalNatsCluster()
    cfg = BusSettings(
        url=cluster.url,
        user="",
        password="",
        domain="t1",
        hub_domain="hub",
        max_bytes=1024 * 1024,
        max_msgs=50,
    )
    member = str(TypeID("member"))
    topic = "ret.cycles"

    async def run_cycles() -> list[str]:
        got: list[str] = []
        async with connect(cfg) as nb:
            await nb.subscribe(member, topic)
            for cycle in range(3):
                for i in range(40):
                    await nb.publish(
                        Envelope(
                            new_message_id(),
                            topic,
                            member,
                            datetime.now(tz=UTC),
                            0,
                            f"c{cycle}-{i}",
                        )
                    )
                target = (cycle + 1) * 40
                deadline = time.monotonic() + 20.0
                while time.monotonic() < deadline and len(got) < target:
                    got.extend(e.body for e in await nb.fetch(member, timeout=0.15))
        return got

    async def run_offline_thirty() -> int:
        async with connect(cfg) as nb:
            for i in range(30):
                await nb.publish(
                    Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, f"off-{i}")
                )
            return (await nb._leaf.stream_info("BUS_t1")).state.messages  # pyright: ignore[reportPrivateUsage]

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            delivered = asyncio.run(run_cycles())
            cluster.stop_hub()
            offline_count = asyncio.run(run_offline_thirty())
    finally:
        cluster.close()
    assert len(delivered) == 120
    assert len(set(delivered)) == 120
    assert offline_count == 30


async def _publish_with_retry(
    bus: NatsBus, message: Envelope, ready: asyncio.Event, drained: asyncio.Event
) -> int:
    deadline = time.monotonic() + 20
    delay = 0.005
    retries = 0
    while True:
        try:
            await bus.publish(message)
            return retries
        except BusError:
            if time.monotonic() >= deadline:
                raise
        retries += 1
        drained.clear()
        ready.set()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(drained.wait(), timeout=delay)
        delay = min(2 * delay, 0.025)


async def _drain_burst(bus: NatsBus, member: str, ready: asyncio.Event) -> AsyncIterator[list[str]]:
    # Let the publisher saturate the streams before the first fetch.
    await ready.wait()
    while True:
        ready.clear()
        batch = await bus.fetch(member, timeout=0.1)
        if batch:
            yield [e.body for e in batch]
        else:
            # The leaf source may make more messages visible after an empty fetch.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(ready.wait(), timeout=0.025)


def test_three_hundred_message_burst_delivers_all() -> None:
    """300-msg burst at max_msgs=50: publish raises when full; callers retry as drainer reclaims."""
    cluster = _LocalNatsCluster()
    cfg = BusSettings(
        url=cluster.url,
        user="",
        password="",
        domain="t1",
        hub_domain="hub",
        max_bytes=1024 * 1024,
        max_msgs=50,
    )
    member = str(TypeID("member"))
    topic = "ret.burst"
    expected = tuple(f"b-{i}" for i in range(300))

    async def scenario() -> tuple[list[str], int]:
        ready = asyncio.Event()
        drained = asyncio.Event()
        async with connect(cfg) as nb_pub, connect(cfg) as nb_sub:
            await nb_sub.subscribe(member, topic)

            async def publisher() -> int:
                retries = 0
                for body in expected:
                    env_item = Envelope(
                        new_message_id(), topic, member, datetime.now(tz=UTC), 0, body
                    )
                    retries += await _publish_with_retry(nb_pub, env_item, ready, drained)
                ready.set()
                return retries

            async def drainer() -> list[str]:
                got: list[str] = []
                async for batch in _drain_burst(nb_sub, member, ready):
                    got.extend(batch)
                    drained.set()
                    if len(got) >= len(expected):
                        return got
                return got

            async with asyncio.timeout(60), asyncio.TaskGroup() as tasks:
                publication = tasks.create_task(publisher())
                delivery = tasks.create_task(drainer())
        return delivery.result(), publication.result()

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            delivered, retries = asyncio.run(scenario())
    finally:
        cluster.close()
    assert retries > 0
    assert Counter(delivered) == Counter(expected)


def test_overlapping_subscriptions_concurrent_fetch_never_double_delivers() -> None:
    """Overlapping room.d + room.*: acking one copy must not let the other copy double-deliver."""
    cluster = _LocalNatsCluster()
    member = str(TypeID("member"))

    async def scenario() -> int:
        async with connect(cluster.settings) as nb:
            await nb.subscribe(member, "room.d")
            await nb.subscribe(member, "room.*")
            await nb.publish(
                Envelope(new_message_id(), "room.d", member, datetime.now(tz=UTC), 0, "once")
            )
            await _wait_for_pending(nb, member, 2, 3.0)

            # Hold room.*'s copy in-flight while fetch() claims and acks room.d's copy.
            wild_consumer = nb._consumer(member, "room.*")  # pyright: ignore[reportPrivateUsage]
            psub = await nb._hub.pull_subscribe_bind(wild_consumer, "BUS")  # pyright: ignore[reportPrivateUsage]
            held = await psub.fetch(1, timeout=1.0)
            b1 = await nb.fetch(member, timeout=0.3)
            for msg in held:
                await msg.nak()
            b2 = await nb.fetch(member, timeout=0.3)
            return len(b1) + len(b2)

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            total = asyncio.run(scenario())
    finally:
        cluster.close()
    assert total == 1


def test_fetch_ignores_stale_leaf_incarnation_header() -> None:
    """fetch() must ignore old-leaf messages on HUB_STREAM and not purge a recreated leaf."""
    cluster = _LocalNatsCluster()
    member = str(TypeID("member"))
    topic = "ret.fetch.inc"

    async def scenario() -> int:
        async with connect(cluster.settings) as nb:
            await nb.subscribe(member, topic)
            for i in range(5):
                await nb.publish(
                    Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, f"old-{i}")
                )
            await _wait_for_pending(nb, member, 5, 3.0)

            hub_info = await nb._hub.stream_info("BUS")  # pyright: ignore[reportPrivateUsage]
            hub_info.config.sources = []
            await nb._hub.update_stream(hub_info.config)  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
            await nb._leaf.delete_stream("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            await nb._leaf.add_stream(  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
                name="BUS_t1",
                subjects=[f"{PREFIX}>"],
                max_msgs=4,
            )
            for i in range(2):
                await nb.publish(
                    Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, f"new-{i}")
                )
            # Fetch the 5 old messages from HUB_STREAM; must not record seq 5 or purge new msgs.
            fetched = await nb.fetch(member, timeout=0.5)
            assert len(fetched) == 5
            await nb._reclaim_sourced_leaf("BUS_t1", force=True)  # pyright: ignore[reportPrivateUsage]
            return (await nb._leaf.stream_info("BUS_t1")).state.messages  # pyright: ignore[reportPrivateUsage]

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            remaining = asyncio.run(scenario())
    finally:
        cluster.close()
    assert remaining == 2


def test_apply_retention_enforces_discard_new_on_existing_leaf_stream() -> None:
    """ensure() updates an existing leaf stream with DiscardPolicy.OLD to DiscardPolicy.NEW."""
    cluster = _LocalNatsCluster()

    async def scenario() -> DiscardPolicy | None:
        async with connect(cluster.settings) as nb:
            info = await nb._leaf.stream_info("BUS_t1")  # pyright: ignore[reportPrivateUsage]
            info.config.discard = DiscardPolicy.OLD
            await nb._leaf.update_stream(info.config)  # pyright: ignore[reportPrivateUsage,reportUnknownMemberType]
            assert (await nb._leaf.stream_info("BUS_t1")).config.discard == DiscardPolicy.OLD  # pyright: ignore[reportPrivateUsage]
            await nb.ensure()
            return (await nb._leaf.stream_info("BUS_t1")).config.discard  # pyright: ignore[reportPrivateUsage]

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            discard = asyncio.run(scenario())
    finally:
        cluster.close()
    assert discard == DiscardPolicy.NEW


def test_ensure_cas_concurrent_leaves_leave_domain_and_lease_renewal() -> None:
    """20 concurrent leaves all register; leave_domain removes one; lock lease renews past TTL."""
    cluster = _LocalNatsCluster()
    domains = [f"leaf{i}" for i in range(20)]

    async def scenario() -> tuple[set[str], set[str], list[str]]:
        async with connect(cluster.settings) as nb:
            await asyncio.gather(*(nb._register_source_cas(d) for d in domains))  # pyright: ignore[reportPrivateUsage]
            kv = await nb._raw_bucket("bus_sources")  # pyright: ignore[reportPrivateUsage]
            await nb._reconcile_hub_sources(kv)  # pyright: ignore[reportPrivateUsage]
            after_join = {
                s.name
                for s in (await nb._hub.stream_info("BUS")).config.sources or []  # pyright: ignore[reportPrivateUsage]
            }
            await nb.leave_domain("leaf0")
            after_leave = {
                s.name
                for s in (await nb._hub.stream_info("BUS")).config.sources or []  # pyright: ignore[reportPrivateUsage]
            }

            # Lease renewal: writer A holds lock past TTL (0.3s); writer B must wait until A exits.
            events: list[str] = []
            acquired = asyncio.Event()

            async def writer_a() -> None:
                async with nb._hub_sources_lock(ttl=0.3) as check_alive:  # pyright: ignore[reportPrivateUsage]
                    events.append("A-in")
                    acquired.set()
                    await asyncio.sleep(0.55)
                    check_alive()
                    events.append("A-out")

            async def writer_b() -> None:
                await acquired.wait()
                async with nb._hub_sources_lock(ttl=0.3) as check_alive:  # pyright: ignore[reportPrivateUsage]
                    events.append("B-in")
                    check_alive()
                    events.append("B-out")

            await asyncio.gather(writer_a(), writer_b())

            # Lost lease: if lock key is overwritten, check_alive() aborts with BusError.
            lock_kv = await nb._raw_bucket("bus_sources_lock", ttl=0.3)  # pyright: ignore[reportPrivateUsage]
            with pytest.raises(BusError, match="lease lost"):
                async with nb._hub_sources_lock(ttl=0.3) as check_alive:  # pyright: ignore[reportPrivateUsage]
                    await lock_kv.put("hub-sources-lock", b"stolen")
                    await asyncio.sleep(0.15)
                    check_alive()
            await lock_kv.delete("hub-sources-lock")

            # Blocked event loop past TTL: local monotonic deadline must abort before writing.
            with pytest.raises(BusError, match="lease lost"):
                async with nb._hub_sources_lock(ttl=0.25) as check_alive:  # pyright: ignore[reportPrivateUsage]
                    time.sleep(0.3)
                    check_alive()

            return after_join, after_leave, events

    try:
        with env.scope({"TAU_BUS_URL": cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            after_join, after_leave, events = asyncio.run(scenario())
    finally:
        cluster.close()
    assert {f"BUS_{d}" for d in domains} <= after_join
    assert "BUS_leaf0" not in after_leave
    assert "BUS_leaf1" in after_leave
    assert events == ["A-in", "A-out", "B-in", "B-out"]
