"""Hypothesis stateful conformance model driving the real NatsBus adapter (model-0007)."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Coroutine, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from typeid import TypeID

from tau.adapters import env
from tau.adapters.bus_nats import PREFIX, BusSettings, connect
from tau.domain.bus import Envelope, new_message_id, subject_matches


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


class _LocalNatsCluster:
    """Shared throwaway localhost hub + leaf for fast stateful conformance testing."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        hub_port, leaf_link, leaf_port = _port(), _port(), _port()
        (root / "hub.conf").write_text(
            f"listen: 127.0.0.1:{hub_port}\nserver_name: hub\n"
            f'jetstream {{ store_dir: "{root}/hub", domain: hub }}\n'
            f"leafnodes {{ listen: 127.0.0.1:{leaf_link} }}\n"
        )
        (root / "leaf.conf").write_text(
            f"listen: 127.0.0.1:{leaf_port}\nserver_name: t1\n"
            f'jetstream {{ store_dir: "{root}/leaf", domain: t1 }}\n'
            f'leafnodes {{ remotes = [ {{ url: "nats-leaf://127.0.0.1:{leaf_link}" }} ] }}\n'
        )
        self._hub = _serve(root / "hub.conf", hub_port)
        self._leaf = _serve(root / "leaf.conf", leaf_port)
        self.url = f"nats://127.0.0.1:{leaf_port}"
        self.settings = BusSettings(
            url=self.url, user="", password="", domain="t1", hub_domain="hub"
        )
        time.sleep(1.0)

    def close(self) -> None:
        for proc in (self._leaf, self._hub):
            proc.terminate()
            proc.wait(timeout=10)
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
        self.member = str(TypeID("member"))
        self.prefix = f"c{_run_seq[0]}."
        self.patterns: set[str] = set()
        self.all_published_ids: set[str] = set()
        self.expected_ids: set[str] = set()
        self.delivered_ids: list[str] = []
        self.duplicates: list[str] = []

    def _run[T](self, coro_fn: Callable[[], Coroutine[object, object, T]]) -> T:
        with env.scope({"TAU_BUS_URL": self.cluster.url, "TAU_BUS_DOMAIN": "t1"}):
            return asyncio.run(coro_fn())

    @rule(suffix=st.sampled_from(["a", "b", "*"]))
    def subscribe(self, suffix: str) -> None:
        topic = f"{self.prefix}{suffix}"

        async def go() -> None:
            async with connect(self.cluster.settings) as nb:
                await nb.subscribe(self.member, topic, ack_wait=0.3)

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
        self.all_published_ids.add(msg.id)
        if any(subject_matches(p, topic) for p in self.patterns):
            self.expected_ids.add(msg.id)

    @rule()
    def publish_poison(self) -> None:
        topic = f"{self.prefix}a"

        async def go() -> None:
            async with connect(self.cluster.settings) as nb:
                await nb._leaf.publish(f"{PREFIX}{topic}", b"not-json")  # pyright: ignore[reportPrivateUsage]

        self._run(go)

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

        taken: list[Envelope] = self._run(go)
        for env_item in taken:
            if env_item.id in self.delivered_ids:
                self.duplicates.append(env_item.id)
            self.delivered_ids.append(env_item.id)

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
            "from tau.adapters import env\n"
            "from tau.app import bus\n"
            f"with env.scope({{'TAU_BUS_URL': {self.cluster.url!r}, 'TAU_BUS_DOMAIN': 't1'}}):\n"
            f"    bus.drain({self.member!r}, wait_s=0.15, on_messages=lambda _m: os._exit(9))\n"
        )
        subprocess.run([sys.executable, "-c", child_code], check=False)

    @rule()
    def watch_check(self) -> None:
        if not self.patterns:
            return

        async def go() -> int:
            async with connect(self.cluster.settings) as nb:
                return await nb.waiting(self.member)

        assert self._run(go) >= 0

    @invariant()
    def at_most_once_per_member(self) -> None:
        assert not self.duplicates, f"duplicate deliveries: {self.duplicates}"

    @invariant()
    def no_phantom_messages(self) -> None:
        assert set(self.delivered_ids) <= self.all_published_ids

    def teardown(self) -> None:
        """Final drain: every expected message is delivered (no message lost) and inbox is clean."""
        if not self.patterns:
            return

        async def drain_all() -> tuple[list[Envelope], int]:
            collected: list[Envelope] = []
            async with connect(self.cluster.settings) as nb:
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    batch = await nb.fetch(self.member, timeout=0.15)
                    collected.extend(batch)
                    seen_all = (
                        set(self.delivered_ids) | {e.id for e in collected} >= self.expected_ids
                    )
                    if seen_all and await nb.waiting(self.member) == 0:
                        break
                    await asyncio.sleep(0.05)
                return collected, await nb.waiting(self.member)

        final_batch, remaining = self._run(drain_all)
        for env_item in final_batch:
            assert env_item.id not in self.delivered_ids, f"duplicate on final drain: {env_item.id}"
            self.delivered_ids.append(env_item.id)
        assert self.expected_ids <= set(self.delivered_ids) <= self.all_published_ids
        assert remaining == 0


RealBusConformance.TestCase.settings = settings(
    max_examples=12, stateful_step_count=10, derandomize=True, deadline=None
)
TestRealBusConformance = RealBusConformance.TestCase
