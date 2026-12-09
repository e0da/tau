"""Executable pytest-bdd bindings for docs/specs/bus.feature, against a real NATS hub and leaf."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path

import nats
import pytest
from nats.aio.client import Client as NatsClient
from pytest_bdd import given, parsers, scenarios, then, when
from typeid import TypeID

from tau import compose
from tau.adapters import env
from tau.adapters.bus_nats import NatsBus, connect
from tau.app import bus
from tau.contracts.bus import BusError

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "bus.feature"))


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(conf: Path, port: int) -> subprocess.Popen[bytes]:
    log = conf.with_suffix(".log")
    proc = subprocess.Popen([str(shutil.which("nats-server")), "-c", str(conf), "-l", str(log)])
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"nats-server on {port} exited with code {proc.returncode}")
        if log.exists() and "Server is ready" in log.read_text(errors="replace"):
            return proc
        time.sleep(0.05)
    proc.kill()
    raise RuntimeError(f"nats-server on {port} did not start")


def _start_cluster(
    tmp_path: Path, *, port_fn: Callable[[], int] = _port, max_attempts: int = 5
) -> tuple[subprocess.Popen[bytes], subprocess.Popen[bytes], int]:
    last_err: RuntimeError | None = None
    for attempt in range(max_attempts):
        attempt_dir = tmp_path / f"attempt-{attempt}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        hub_port, leaf_link, leaf_port = port_fn(), port_fn(), port_fn()
        hub_conf, leaf_conf = attempt_dir / "hub.conf", attempt_dir / "leaf.conf"
        hub_conf.write_text(
            f"listen: 127.0.0.1:{hub_port}\nserver_name: hub\n"
            f'jetstream {{ store_dir: "{attempt_dir}/hub", domain: hub }}\n'
            f"leafnodes {{ listen: 127.0.0.1:{leaf_link} }}\n"
        )
        leaf_conf.write_text(
            f"listen: 127.0.0.1:{leaf_port}\nserver_name: t1\n"
            f'jetstream {{ store_dir: "{attempt_dir}/leaf", domain: t1 }}\n'
            f'leafnodes {{ remotes = [ {{ url: "nats-leaf://127.0.0.1:{leaf_link}" }} ] }}\n'
        )
        hub: subprocess.Popen[bytes] | None = None
        try:
            hub = _serve(hub_conf, hub_port)
            node = _serve(leaf_conf, leaf_port)
            return hub, node, leaf_port
        except RuntimeError as err:
            last_err = err
            if hub is not None:
                hub.terminate()
                hub.wait(timeout=10)
    assert last_err is not None
    raise last_err


_server_state: dict[str, int] = {"starts": 0}


async def _wait_for_leaf_ready(url: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            nc = await nats.connect(url, connect_timeout=0.2)
            try:
                await nc.jetstream(domain="hub").streams_info()
                return
            finally:
                await nc.close()
        except Exception:
            await asyncio.sleep(0.05)
    raise RuntimeError(f"NATS leaf link on {url} did not become ready")


async def _delete_domain_streams(nc: NatsClient, domain: str) -> None:
    js = nc.jetstream(domain=domain)
    for info in await js.streams_info():
        if info.config.name:
            await js.delete_stream(info.config.name)


async def _reset_jetstream(url: str) -> None:
    nc = await nats.connect(url)
    try:
        for domain in ("t1", "hub"):
            await _delete_domain_streams(nc, domain)
    finally:
        await nc.close()


@pytest.fixture(scope="session")
def nats_cluster(tmp_path_factory: pytest.TempPathFactory) -> Generator[str]:
    """One shared hub (domain `hub`) + leaf (domain `t1`) per test session."""
    _server_state["starts"] += 1
    tmp_path = tmp_path_factory.mktemp("nats-cluster")
    hub, node, leaf_port = _start_cluster(tmp_path)
    leaf_url = f"nats://127.0.0.1:{leaf_port}"
    asyncio.run(_wait_for_leaf_ready(leaf_url))
    try:
        yield leaf_url
    finally:
        for proc in (node, hub):
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture
def leaf(nats_cluster: str) -> Generator[str]:
    """Per-test clean JetStream state on the shared session NATS cluster."""
    asyncio.run(_reset_jetstream(nats_cluster))
    with env.scope({"TAU_BUS_URL": nats_cluster, "TAU_BUS_DOMAIN": "t1"}):
        yield nats_cluster


def test_nats_cluster_starts_once_per_session(nats_cluster: str) -> None:
    assert nats_cluster.startswith("nats://")
    assert _server_state["starts"] == 1


class World:
    def __init__(self) -> None:
        self.members: dict[str, str] = {}  # "alpha" -> uuid
        self.labels: dict[str, str] = {}  # label -> uuid
        self.error: BusError | None = None
        self.watched: bool | None = None
        self.last_env: bus.Envelope | None = None

    def ep(self, name: str) -> str:
        return self.labels.get(name) or self.members[name]


@pytest.fixture
def world() -> World:
    return World()


class _Quiet:
    """A terminal for tests: a fixed identity and no terminal to label."""

    def __init__(self, member: str) -> None:
        self._member = member

    def identity(self) -> str:
        return self._member

    def rename(self, label: str) -> None:
        del label


def _join(world: World, name: str, label: str) -> None:
    member = world.members.setdefault(name, str(TypeID(prefix="member")))
    bus.join(member, label, port=compose.bus_port(), host=_Quiet(member))
    world.labels[label] = member


@given("a running NATS leaf")
def _running(leaf: str) -> None:
    assert leaf.startswith("nats://")


@given(parsers.parse('member "{name}" has joined with label "{label}"'))
def _joined(world: World, name: str, label: str) -> None:
    _join(world, name, label)


@when(parsers.parse('member "{name}" joins with label "{label}"'))
def _joins(world: World, name: str, label: str) -> None:
    try:
        _join(world, name, label)
    except BusError as err:
        world.error = err


@given(parsers.parse('"{a}" and "{b}" subscribe to "{topic}"'))
def _both_subscribe(world: World, a: str, b: str, topic: str) -> None:
    for who in (a, b):
        bus.subscribe(world.ep(who), topic, port=compose.bus_port())


@given(parsers.parse('"{who}" subscribes to "{topic}"'))
def _subscribes(world: World, who: str, topic: str) -> None:
    bus.subscribe(world.ep(who), topic, port=compose.bus_port())


@when(parsers.parse('"{who}" sends "{body}" to "{target}"'))
def _sends(world: World, who: str, body: str, target: str) -> None:
    try:
        world.last_env = bus.send(world.ep(who), target, body, port=compose.bus_port())
    except BusError as err:
        world.error = err


@when(parsers.parse('"{who}" publishes "{body}" to "{topic}"'))
def _publishes(world: World, who: str, body: str, topic: str) -> None:
    world.last_env = bus.publish(world.ep(who), topic, body, port=compose.bus_port())


@when("the transport redelivers it after its dedupe window")
def _redeliver(world: World) -> None:
    env_ = world.last_env
    assert env_ is not None

    async def again() -> None:
        async with connect(compose.bus_settings()) as nb:
            await nb.publish(env_, transport_id=f"{env_.id}-after-window")

    asyncio.run(again())


@when(parsers.parse('"{who}" watches with a {seconds:d} second timeout'))
def _watches(world: World, who: str, seconds: int) -> None:
    world.watched = bus.watch(
        world.ep(who), timeout_s=max(seconds, 1.0), poll_s=0.02, port=compose.bus_port()
    )


@when(parsers.parse('"{who}" leaves'))
def _leaves(world: World, who: str) -> None:
    bus.leave(world.ep(who), port=compose.bus_port())


@when(parsers.re(r"^\"(?P<who>[^\"]+)\" updates \"(?P<key>[^\"]+)\" with '(?P<patch>[^']+)'$"))
def _updates(world: World, who: str, key: str, patch: str) -> None:
    bus.set_state(world.ep(who), key, patch, port=compose.bus_port())


@when(
    parsers.re(
        r"^\"(?P<who>[^\"]+)\" updates \"(?P<key>[^\"]+)\" with '(?P<patch>[^']+)' "
        r"while another writer updates it with '(?P<other>[^']+)'$"
    )
)
def _updates_racing(
    world: World, who: str, key: str, patch: str, other: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other writer's update lands between this writer's read and its write."""
    original = NatsBus.state_put
    fired: list[bool] = []

    async def interleaved(self: NatsBus, key_: str, value: bytes, revision: int) -> int | None:
        if not fired:
            fired.append(True)
            _, current = await self.state_get(key_)
            assert await original(self, key_, other.encode(), current)  # key starts empty
        return await original(self, key_, value, revision)

    monkeypatch.setattr(NatsBus, "state_put", interleaved)
    bus.set_state(world.ep(who), key, patch, port=compose.bus_port())
    assert fired, "the other writer never ran"


@when(parsers.parse('"{who}" subscribes to "{first}" while it also subscribes to "{second}"'))
def _subscribes_racing(
    world: World, who: str, first: str, second: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If subscribing reads the subscription list, the second subscribe runs inside that read."""
    member = world.ep(who)
    original = NatsBus.subscriptions
    fired: list[bool] = []

    async def interleaved(self: NatsBus, member: str) -> tuple[str, ...]:
        seen = await original(self, member)
        if not fired:
            fired.append(True)
            other = threading.Thread(
                target=bus.subscribe, args=(member, second), kwargs={"port": compose.bus_port()}
            )
            other.start()
            other.join()
        return seen

    monkeypatch.setattr(NatsBus, "subscriptions", interleaved)
    bus.subscribe(member, first, port=compose.bus_port())
    monkeypatch.setattr(NatsBus, "subscriptions", original)
    if not fired:  # subscribing never reads the list, so there is no window to race in
        bus.subscribe(member, second, port=compose.bus_port())


@then(parsers.parse('the subscriptions of "{who}" include "{first}" and "{second}"'))
def _subscriptions_hold(world: World, who: str, first: str, second: str) -> None:
    assert {first, second} <= set(bus.subscriptions(world.ep(who), port=compose.bus_port()))


async def _consumer_pending_counts(url: str) -> tuple[int, int]:
    nc = await nats.connect(url)
    try:
        js = nc.jetstream(domain="hub")
        pending = 0
        ack_pending = 0
        consumer_count = 0
        for s_info in await js.streams_info():
            if not s_info.config.name:
                continue
            for c_info in await js.consumers_info(s_info.config.name):
                consumer_count += 1
                pending += c_info.num_pending or 0
                ack_pending += c_info.num_ack_pending or 0
        assert consumer_count > 0, "expected at least one hub consumer"
        return pending, ack_pending
    finally:
        await nc.close()


def _drained(world: World, who: str, expected_count: int = 1) -> list[str]:
    deadline = time.monotonic() + 3.0
    got: list[str] = []
    while time.monotonic() < deadline and len(got) < expected_count:
        batch = [e.body for e in bus.drain(world.ep(who), wait_s=0.05, port=compose.bus_port())]
        if batch:
            got.extend(batch)
        else:
            time.sleep(0.02)
    # Always drain once more to catch unexpected duplicate deliveries
    got.extend(e.body for e in bus.drain(world.ep(who), wait_s=0.05, port=compose.bus_port()))
    return got


@then(parsers.re(r'^"(?P<who>[^"]+)" drains "(?P<body>[^"]+)"$'))
def _drains(world: World, who: str, body: str) -> None:
    assert _drained(world, who, expected_count=1) == [body]


@then(parsers.re(r"^\"(?P<who>[^\"]+)\" drains '(?P<first>[^']+)' then '(?P<second>[^']+)'$"))
def _drains_two(world: World, who: str, first: str, second: str) -> None:
    assert _drained(world, who, expected_count=2) == [first, second]


@then(parsers.parse('draining "{who}" again yields nothing'))
def _empty(world: World, who: str, leaf: str) -> None:
    assert asyncio.run(_consumer_pending_counts(leaf)) == (0, 0)
    assert bus.drain(world.ep(who), wait_s=0.05, port=compose.bus_port()) == ()


@then(parsers.parse('the send fails naming "{name}"'))
def _send_failed(world: World, name: str) -> None:
    assert world.error is not None and name in str(world.error)


@then(parsers.parse('the join fails naming "{name}"'))
def _join_failed(world: World, name: str) -> None:
    assert world.error is not None and name in str(world.error)


@then("the publish succeeds")
def _published(world: World) -> None:
    assert world.last_env is not None and world.error is None


@then("the watch reports messages waiting")
def _waiting(world: World) -> None:
    assert world.watched is True


@then(parsers.re(r"^getting \"(?P<key>[^\"]+)\" yields '(?P<value>[^']+)'$"))
def _get(world: World, key: str, value: str) -> None:
    assert bus.get(key, port=compose.bus_port()) == value


def test_cluster_startup_retries_on_port_collision(tmp_path: Path) -> None:
    """Reserving the first port forces a bind collision; _start_cluster retries with fresh ports."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        reserved.listen(1)
        busy_port = int(reserved.getsockname()[1])
        calls = 0

        def colliding_port() -> int:
            nonlocal calls
            calls += 1
            return busy_port if calls == 1 else _port()

        hub, node, leaf_port = _start_cluster(tmp_path, port_fn=colliding_port)
        try:
            assert hub.poll() is None
            assert node.poll() is None
            assert leaf_port != busy_port
            assert calls > 3
        finally:
            for proc in (node, hub):
                proc.terminate()
                proc.wait(timeout=10)


def test_bus_leave_succeeds_when_no_labels_exist(nats_cluster: str) -> None:
    """bus.leave() must succeed cleanly when bus_labels has no keys (NoKeysError)."""
    member = str(TypeID("member"))
    with env.scope({"TAU_BUS_URL": nats_cluster, "TAU_BUS_DOMAIN": "t1"}):
        asyncio.run(_reset_jetstream(nats_cluster))
        bus.leave(member, port=compose.bus_port())
