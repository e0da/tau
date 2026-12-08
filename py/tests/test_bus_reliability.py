"""Red-first reliability tests for B1 (ack-after-delivery / bad payload) and B2 (ack-pending)."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typeid import TypeID

from tau.adapters import env
from tau.adapters.bus_nats import HUB_STREAM, PREFIX, connect
from tau.app import bus
from tau.domain.bus import Envelope, new_message_id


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


def test_b1_bad_payload_is_naked_and_does_not_lose_valid_messages(leaf: str) -> None:
    """B1: a corrupt message is nak'd (never acked) and valid messages still reach the caller."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.b1"

    async def scenario() -> tuple[tuple[Envelope, ...], int]:
        async with connect(bus.settings()) as nb:
            await nb.subscribe(member, topic)
            good = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "valid")
            await nb.publish(good)
            # Publish a corrupt payload directly to the leaf stream.
            await nb._leaf.publish(f"{PREFIX}{topic}", b"not-json")  # type: ignore[attr-defined]
            await asyncio.sleep(0.3)
            taken = await nb.fetch(member, timeout=0.2)
            remaining = await nb.waiting(member)
            return taken, remaining

    taken, remaining = asyncio.run(scenario())
    assert [e.body for e in taken] == ["valid"]
    assert remaining >= 1  # corrupt message was nak'd, never silently acked


def test_b1_caller_failure_does_not_mark_seen_or_ack_messages(leaf: str) -> None:
    """B1: if the caller fails while receiving, messages are nak'd and redelivered intact."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.b1fail"

    def boom(_envelopes: tuple[Envelope, ...]) -> None:
        raise RuntimeError("caller crashed before persisting")

    async def scenario() -> tuple[Envelope, ...]:
        async with connect(bus.settings()) as nb:
            await nb.subscribe(member, topic)
            env1 = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "keep-me")
            await nb.publish(env1)
            await asyncio.sleep(0.3)
            with pytest.raises(RuntimeError, match="caller crashed"):
                await nb.fetch(member, timeout=0.2, on_messages=boom)
            return await nb.fetch(member, timeout=0.5)

    recovered = asyncio.run(scenario())
    assert [e.body for e in recovered] == ["keep-me"]


def test_b2_ack_pending_is_counted_and_redelivered_after_ack_wait(leaf: str) -> None:
    """B2: a taken-but-unacked message stays visible to waiting() and redelivers after ack_wait."""
    del leaf
    member = str(TypeID("member"))
    topic = "room.b2"

    async def scenario() -> tuple[int, tuple[Envelope, ...]]:
        async with connect(bus.settings()) as nb:
            await nb.subscribe(member, topic, ack_wait=0.5)
            env1 = Envelope(new_message_id(), topic, member, datetime.now(tz=UTC), 0, "stuck")
            await nb.publish(env1)
            await asyncio.sleep(0.3)
            # Pull without acking (simulates a crashed reader leaving message in num_ack_pending).
            consumer = nb._consumer(member, topic)  # pyright: ignore[reportPrivateUsage]
            sub = await nb._hub.pull_subscribe_bind(consumer, HUB_STREAM)  # pyright: ignore[reportPrivateUsage]
            msgs = await sub.fetch(batch=1, timeout=1.0)
            assert len(msgs) == 1
            await sub.unsubscribe()
            # While unacked, waiting() must still report it (> 0).
            while_unacked = await nb.waiting(member)
            # After ack_wait expires, fetch() must see and redeliver it.
            await asyncio.sleep(0.7)
            redelivered = await nb.fetch(member, timeout=0.5)
            return while_unacked, redelivered

    while_unacked, redelivered = asyncio.run(scenario())
    assert while_unacked >= 1
    assert [e.body for e in redelivered] == ["stuck"]
