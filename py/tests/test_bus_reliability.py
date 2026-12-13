"""Red-first reliability tests for B1 (at-most-once, dead-letter, ack-after-delivery) and B2."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typeid import TypeID

from tau import composition
from tau.adapters import env
from tau.adapters.bus.nats import HUB_STREAM, PREFIX, connect
from tau.composition import actions
from tau.contracts.bus import Envelope
from tau.domain.bus import new_message_id


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(conf: Path, port: int) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen([str(shutil.which("nats-server")), "-c", str(conf)])
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return proc
        time.sleep(0.05)
    proc.kill()
    raise RuntimeError(f"nats-server on {port} did not start")


async def _wait_until(pred: Callable[[], Awaitable[bool]], *, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if await pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"condition not met within {timeout_s}s")


@pytest.fixture
def leaf(tmp_path: Path) -> Iterator[str]:
    """A throwaway hub and leaf on localhost."""
    hub_port, leaf_link, leaf_port = _port(), _port(), _port()
    hub_conf, leaf_conf = tmp_path / "hub.conf", tmp_path / "leaf.conf"
    hub_conf.write_text(
        f"listen: 127.0.0.1:{hub_port}\nserver_name: hub\n"
        f'jetstream {{ store_dir: "{tmp_path}/hub", domain: hub }}\n'
        f"leafnodes {{ listen: 127.0.0.1:{leaf_link} }}\n"
    )
    leaf_conf.write_text(
        f"listen: 127.0.0.1:{leaf_port}\nserver_name: t1\n"
        f'jetstream {{ store_dir: "{tmp_path}/leaf", domain: t1 }}\n'
        f'leafnodes {{ remotes = [ {{ url: "nats-leaf://127.0.0.1:{leaf_link}" }} ] }}\n'
    )
    hub = _serve(hub_conf, hub_port)
    node = _serve(leaf_conf, leaf_port)
    time.sleep(1.0)
    try:
        with env.scope({"TAU_BUS_URL": f"nats://127.0.0.1:{leaf_port}", "TAU_BUS_DOMAIN": "t1"}):
            yield f"nats://127.0.0.1:{leaf_port}"
    finally:
        for proc in (node, hub):
            proc.terminate()
            proc.wait(timeout=10)


def test_b1_concurrent_fetches_on_overlapping_topics_deliver_at_most_once(leaf: str) -> None:
    """Finding #1: two concurrent fetches on room.c and room.* deliver the message once total."""
    del leaf
    member = str(TypeID("member"))

    async def scenario() -> list[tuple[Envelope, ...]]:
        async with (
            connect(composition.bus_settings()) as nb1,
            connect(composition.bus_settings()) as nb2,
        ):
            await nb1.subscribe(member, "room.c")
            await nb1.subscribe(member, "room.*")
            msg = Envelope(new_message_id(), "room.c", member, datetime.now(tz=UTC), 0, "once")
            await nb1.publish(msg)
            await _wait_until(lambda: _gte(nb1.waiting(member), 2))
            r1, r2 = await asyncio.gather(
                nb1.fetch(member, timeout=0.3),
                nb2.fetch(member, timeout=0.3),
            )
            return [r1, r2]

    r1, r2 = asyncio.run(scenario())
    delivered = [*r1, *r2]
    assert [e.body for e in delivered] == ["once"]


async def _gte(coro: Awaitable[int], n: int) -> bool:
    return (await coro) >= n


def test_b1_poison_message_is_deadlettered_and_never_jams_inbox(leaf: str) -> None:
    """Finding #2: corrupt payload is dead-lettered outside bus.> + termed; no DLQ loop or nak."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.poison"

    async def scenario() -> tuple[tuple[Envelope, ...], int, int, int]:
        async with connect(composition.bus_settings()) as nb:
            await nb.subscribe(member, ">", ack_wait=0.3)
            good = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "valid")
            await nb.publish(good)
            await nb._leaf.publish(f"{PREFIX}{topic}", b"not-json")  # pyright: ignore[reportPrivateUsage]
            await _wait_until(lambda: _gte(nb.waiting(member), 2))
            taken = await nb.fetch(member, timeout=0.2)
            for _ in range(5):
                assert await nb.fetch(member, timeout=0.1) == ()
            stream_msgs = (await nb._hub.stream_info(HUB_STREAM)).state.last_seq  # pyright: ignore[reportPrivateUsage]
            return taken, await nb.waiting(member), await nb.ack_pending(member), stream_msgs

    taken, remaining, in_flight, stream_msgs = asyncio.run(scenario())
    assert [e.body for e in taken] == ["valid"]
    assert remaining == 0
    assert in_flight == 0
    assert stream_msgs == 2


def test_b1_crash_after_claim_os_exit_recovers_message(leaf: str) -> None:
    """PR 86 re-check: subprocess os._exit inside on_messages must not lose the message."""
    member = str(TypeID("member"))
    topic = "room.crash"

    async def setup() -> None:
        async with connect(composition.bus_settings()) as nb:
            await nb.subscribe(member, topic, ack_wait=0.5)
            msg = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "survive")
            await nb.publish(msg)
            await _wait_until(lambda: _gte(nb.waiting(member), 1))

    asyncio.run(setup())
    child_code = (
        "import os\n"
        "from tau.adapters import env\n"
        "from tau.composition import actions\n"
        f"with env.scope({{'TAU_BUS_URL': {leaf!r}, 'TAU_BUS_DOMAIN': 't1'}}):\n"
        f"    actions.bus_inbox_drain({member!r}, wait_s=0.3, on_messages=lambda _m: os._exit(9))\n"
    )
    proc = subprocess.run([sys.executable, "-c", child_code], check=False)
    assert proc.returncode == 9

    recovered: tuple[Envelope, ...] = ()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and not recovered:
        recovered = actions.bus_inbox_drain(member, wait_s=0.2)
    assert [e.body for e in recovered] == ["survive"]


def test_b1_caller_failure_preserves_message_for_redelivery(leaf: str) -> None:
    """Finding #3: if on_messages raises, seen is purged, msg is nak'd, and next drain gets it."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.b1fail"

    def boom(_envelopes: tuple[Envelope, ...]) -> None:
        raise RuntimeError("caller crashed before persisting")

    async def scenario() -> tuple[Envelope, ...]:
        async with connect(composition.bus_settings()) as nb:
            await nb.subscribe(member, topic)
            env1 = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "keep-me")
            await nb.publish(env1)
            await _wait_until(lambda: _gte(nb.waiting(member), 1))
            with pytest.raises(RuntimeError, match="caller crashed"):
                await nb.fetch(member, timeout=0.2, on_messages=boom)
            return await nb.fetch(member, timeout=0.5)

    recovered = asyncio.run(scenario())
    assert [e.body for e in recovered] == ["keep-me"]


def test_b2_ack_pending_reported_separately_and_redelivered_after_ack_wait(leaf: str) -> None:
    """Finding #4 / B2: in-flight msg is in ack_pending and redelivers after ack_wait."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.b2"

    async def scenario() -> tuple[int, int, tuple[Envelope, ...]]:
        async with connect(composition.bus_settings()) as nb:
            await nb.subscribe(member, topic, ack_wait=0.5)
            env1 = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "stuck")
            await nb.publish(env1)
            await _wait_until(lambda: _gte(nb.waiting(member), 1))
            consumer = nb._consumer(member, topic)  # pyright: ignore[reportPrivateUsage]
            sub = await nb._hub.pull_subscribe_bind(consumer, HUB_STREAM)  # pyright: ignore[reportPrivateUsage]
            msgs = await sub.fetch(batch=1, timeout=1.0)
            assert len(msgs) == 1
            await sub.unsubscribe()
            waiting_now = await nb.waiting(member)
            in_flight = await nb.ack_pending(member)
            redelivered: tuple[Envelope, ...] = ()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not redelivered:
                redelivered = await nb.fetch(member, timeout=0.2)
            return waiting_now, in_flight, redelivered

    waiting_now, in_flight, redelivered = asyncio.run(scenario())
    assert waiting_now == 1
    assert in_flight == 1
    assert [e.body for e in redelivered] == ["stuck"]


def test_b1_slow_handler_outlasting_ack_wait_delivers_once(leaf: str) -> None:
    """PR 86 round 3: handler outlasting ack_wait sends in_progress + renews lease (no double)."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.slow"
    seen_bodies: list[str] = []

    def slow_handler(envs: tuple[Envelope, ...]) -> None:
        time.sleep(1.5)
        seen_bodies.extend(e.body for e in envs)

    async def scenario() -> tuple[Envelope, ...]:
        async with (
            connect(composition.bus_settings()) as nb1,
            connect(composition.bus_settings()) as nb2,
        ):
            await nb1.subscribe(member, topic, ack_wait=0.5)
            await nb1.publish(
                Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "slow-once")
            )
            await _wait_until(lambda: _gte(nb1.waiting(member), 1))

            async def second_drainer() -> tuple[Envelope, ...]:
                await asyncio.sleep(0.8)
                return await nb2.fetch(member, timeout=0.3)

            _, second = await asyncio.gather(
                nb1.fetch(member, timeout=0.3, on_messages=slow_handler),
                second_drainer(),
            )
            return second

    second = asyncio.run(scenario())
    assert seen_bodies == ["slow-once"]
    assert second == ()


def test_b1_repeated_crash_deadletters_after_cap(leaf: str) -> None:
    """PR 86 round 3: after MAX_CRASH_DELIVERIES crashes, message is dead-lettered and termed."""
    from tau.adapters.bus.nats import MAX_CRASH_DELIVERIES

    del leaf
    member = str(TypeID("member"))
    topic = "room.cap"

    def boom(_m: tuple[Envelope, ...]) -> None:
        raise RuntimeError("crash")

    async def scenario() -> tuple[tuple[Envelope, ...], int]:
        async with connect(composition.bus_settings()) as nb:
            await nb.subscribe(member, topic, ack_wait=0.2)
            await nb.publish(
                Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "crasher")
            )
            for _ in range(MAX_CRASH_DELIVERIES):
                await _wait_until(lambda: _gte(nb.waiting(member), 1))
                with pytest.raises(RuntimeError):
                    await nb.fetch(member, timeout=0.3, on_messages=boom)
            await _wait_until(lambda: _gte(nb.waiting(member), 1))
            final = await nb.fetch(member, timeout=0.3)
            await asyncio.sleep(0.1)
            return final, await nb.waiting(member)

    final, remaining = asyncio.run(scenario())
    assert final == ()
    assert remaining == 0


def test_b1_cas_expired_lease_reclaim_wins_once_and_dead_heartbeat_does_not_fail(leaf: str) -> None:
    """PR 86 r5: two drainers racing an expired lease reclaim once; dead heartbeat is suppressed."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.caslease"

    async def scenario() -> tuple[list[str], tuple[Envelope, ...]]:
        async with connect(composition.bus_settings()) as nb:
            seen = await nb._bucket("bus_seen")  # pyright: ignore[reportPrivateUsage]
            key = f"{member}.msg_expired"
            await seen.create(key, b"claimed:0.000:0")
            r1, r2 = await asyncio.gather(
                nb._reclaim_expired(seen, key),  # pyright: ignore[reportPrivateUsage]
                nb._reclaim_expired(seen, key),  # pyright: ignore[reportPrivateUsage]
            )
            await nb.subscribe(member, topic, ack_wait=0.5)
            await nb.publish(
                Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "hb-ok")
            )
            await _wait_until(lambda: _gte(nb.waiting(member), 1))

            async def dead_hb(*_args: object) -> None:
                raise RuntimeError("heartbeat died")

            orig_hb = nb._heartbeat  # pyright: ignore[reportPrivateUsage]
            nb._heartbeat = dead_hb  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            try:
                taken = await nb.fetch(member, timeout=0.3, on_messages=lambda _m: None)
            finally:
                nb._heartbeat = orig_hb  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            return sorted([r1[0], r2[0]]), taken

    outcomes, taken = asyncio.run(scenario())
    assert outcomes.count("claimed") == 1
    assert [e.body for e in taken] == ["hb-ok"]


def test_b1_stalled_heartbeat_does_not_overwrite_reclaimed_lease(
    leaf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stalled heartbeat + late handler completion must not overwrite a reclaimed lease."""
    import threading

    from tau.adapters.bus import nats as bus_nats

    del leaf
    monkeypatch.setattr(bus_nats, "_LEASE_S", 0.2)
    member, topic, msg_id = str(TypeID("member")), "room.hb_cas", new_message_id()
    key = f"{member}.{msg_id}"
    ev1_in, ev1_go, ev2_in, ev2_go = (threading.Event() for _ in range(4))
    second_bodies: list[str] = []

    def first_handler(_msgs: tuple[Envelope, ...]) -> None:
        ev1_in.set()
        ev1_go.wait(timeout=10.0)

    def second_handler(msgs: tuple[Envelope, ...]) -> None:
        second_bodies.extend(m.body for m in msgs)
        ev2_in.set()
        ev2_go.wait(timeout=10.0)

    async def scenario() -> tuple[bool, bytes, bytes]:
        hb_unblock, hb_stopped = asyncio.Event(), asyncio.Event()
        async with (
            connect(composition.bus_settings()) as nb1,
            connect(composition.bus_settings()) as nb2,
        ):
            seen = await nb1._bucket("bus_seen")  # pyright: ignore[reportPrivateUsage]
            await nb1.subscribe(member, topic, ack_wait=0.25)
            await nb1.publish(
                Envelope(msg_id, topic, member, datetime.now(tz=UTC), 0, "stall-reclaim")
            )
            await _wait_until(lambda: _gte(nb1.waiting(member), 1))
            orig_hb = nb1._heartbeat  # pyright: ignore[reportPrivateUsage]

            async def stalled_hb(*args: object) -> None:
                await hb_unblock.wait()
                await orig_hb(*args)  # type: ignore[arg-type]
                hb_stopped.set()

            nb1._heartbeat = stalled_hb  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            try:
                t1 = asyncio.create_task(nb1.fetch(member, timeout=2.0, on_messages=first_handler))
                assert await asyncio.to_thread(ev1_in.wait, 10.0)
                await asyncio.sleep(0.35)
                t2 = asyncio.create_task(nb2.fetch(member, timeout=3.0, on_messages=second_handler))
                assert await asyncio.to_thread(ev2_in.wait, 10.0)
                hb_unblock.set()
                await asyncio.wait_for(hb_stopped.wait(), timeout=5.0)
                ev1_go.set()
                first_taken = await t1
                assert first_taken == ()
                val_after_first = (await seen.get(key)).value or b""
                ev2_go.set()
                await t2
            finally:
                nb1._heartbeat = orig_hb  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            return hb_stopped.is_set(), val_after_first, (await seen.get(key)).value or b""

    stopped, val_after_first, final_val = asyncio.run(scenario())
    assert second_bodies == ["stall-reclaim"]
    assert stopped and val_after_first.startswith(b"claimed:") and val_after_first.endswith(b":1")
    assert final_val == b"acked"


def test_b1_commit_and_rollback_cas_do_not_overwrite_reclaimed_lease(leaf: str) -> None:
    """Commit CAS and rollback CAS both refuse to overwrite a lease reclaimed by another drainer."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.cas_commit_rb"

    async def scenario() -> tuple[tuple[Envelope, ...], bytes, bytes]:
        async with connect(composition.bus_settings()) as nb:
            seen = await nb._bucket("bus_seen")  # pyright: ignore[reportPrivateUsage]
            await nb.subscribe(member, topic, ack_wait=0.5)

            async def noop_hb(*_args: object) -> None:
                await asyncio.sleep(10.0)

            orig_hb = nb._heartbeat  # pyright: ignore[reportPrivateUsage]
            nb._heartbeat = noop_hb  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
            try:
                # 1. Commit CAS: lease reclaimed while handler runs (heartbeat never fires).
                m1 = new_message_id()
                k1 = f"{member}.{m1}"
                await nb.publish(Envelope(m1, topic, member, datetime.now(tz=UTC), 0, "c1"))
                await _wait_until(lambda: _gte(nb.waiting(member), 1))
                loop = asyncio.get_running_loop()

                def reclaim_during_commit(_msgs: tuple[Envelope, ...]) -> None:
                    fut = asyncio.run_coroutine_threadsafe(
                        seen.put(k1, b"claimed:9999999999.000:1"), loop
                    )
                    fut.result(timeout=2.0)

                taken1 = await nb.fetch(member, timeout=0.3, on_messages=reclaim_during_commit)
                val1 = (await seen.get(k1)).value or b""

                # 2. Rollback CAS: lease reclaimed before handler raises.
                m2 = new_message_id()
                k2 = f"{member}.{m2}"
                await nb.publish(Envelope(m2, topic, member, datetime.now(tz=UTC), 0, "c2"))
                await _wait_until(lambda: _gte(nb.waiting(member), 1))

                def reclaim_then_raise(_msgs: tuple[Envelope, ...]) -> None:
                    fut = asyncio.run_coroutine_threadsafe(
                        seen.put(k2, b"claimed:9999999999.000:1"), loop
                    )
                    fut.result(timeout=2.0)
                    raise RuntimeError("handler boom")

                with pytest.raises(RuntimeError, match="handler boom"):
                    await nb.fetch(member, timeout=0.3, on_messages=reclaim_then_raise)
                val2 = (await seen.get(k2)).value or b""
                return taken1, val1, val2
            finally:
                nb._heartbeat = orig_hb  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]

    taken1, val1, val2 = asyncio.run(scenario())
    assert taken1 == ()
    assert val1 == b"claimed:9999999999.000:1"
    assert val2 == b"claimed:9999999999.000:1"
