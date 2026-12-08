"""Executable pytest-bdd bindings for docs/specs/bus.feature, against a real NATS hub and leaf."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters import env
from tau.adapters.bus_nats import connect
from tau.app import bus
from tau.contracts.bus import BusError

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "bus.feature"))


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
    """A hub (domain `hub`) and one leaf (domain `t1`) joined by a leafnode link."""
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
    time.sleep(1.0)  # let the leaf link come up
    try:
        with env.scope({"TAU_BUS_URL": f"nats://127.0.0.1:{leaf_port}", "TAU_BUS_DOMAIN": "t1"}):
            yield f"nats://127.0.0.1:{leaf_port}"
    finally:
        for proc in (node, hub):
            proc.terminate()
            proc.wait(timeout=10)


class World:
    def __init__(self) -> None:
        self.endpoints: dict[str, str] = {}  # "alpha" -> uuid
        self.labels: dict[str, str] = {}  # label -> uuid
        self.error: BusError | None = None
        self.watched: bool | None = None
        self.last_env: bus.Envelope | None = None

    def ep(self, name: str) -> str:
        return self.labels.get(name) or self.endpoints[name]


@pytest.fixture
def world() -> World:
    return World()


class _Quiet:
    """A pane host for tests: a fixed identity and no terminal to label."""

    def __init__(self, endpoint: str) -> None:
        self._endpoint = endpoint

    def identity(self) -> str:
        return self._endpoint

    def rename(self, label: str) -> None:
        del label


def _join(world: World, name: str, label: str) -> None:
    endpoint = world.endpoints.setdefault(name, str(uuid.uuid4()))
    bus.join(endpoint, label, host=_Quiet(endpoint))
    world.labels[label] = endpoint


@given("a running NATS leaf")
def _running(leaf: str) -> None:
    assert leaf.startswith("nats://")


@given(parsers.parse('endpoint "{name}" has joined with label "{label}"'))
def _joined(world: World, name: str, label: str) -> None:
    _join(world, name, label)


@when(parsers.parse('endpoint "{name}" joins with label "{label}"'))
def _joins(world: World, name: str, label: str) -> None:
    try:
        _join(world, name, label)
    except BusError as err:
        world.error = err


@given(parsers.parse('"{a}" and "{b}" subscribe to "{topic}"'))
def _both_subscribe(world: World, a: str, b: str, topic: str) -> None:
    for who in (a, b):
        bus.subscribe(world.ep(who), topic)


@given(parsers.parse('"{who}" subscribes to "{topic}"'))
def _subscribes(world: World, who: str, topic: str) -> None:
    bus.subscribe(world.ep(who), topic)


@when(parsers.parse('"{who}" sends "{body}" to "{target}"'))
def _sends(world: World, who: str, body: str, target: str) -> None:
    try:
        world.last_env = bus.send(world.ep(who), target, body)
    except BusError as err:
        world.error = err


@when(parsers.parse('"{who}" publishes "{body}" to "{topic}"'))
def _publishes(world: World, who: str, body: str, topic: str) -> None:
    world.last_env = bus.publish(world.ep(who), topic, body)


@when("the transport redelivers it after its dedupe window")
def _redeliver(world: World) -> None:
    env_ = world.last_env
    assert env_ is not None

    async def again() -> None:
        async with connect(bus.settings()) as nb:
            await nb.publish(env_, transport_id=f"{env_.id}-after-window")

    asyncio.run(again())


@when(parsers.parse('"{who}" watches with a {seconds:d} second timeout'))
def _watches(world: World, who: str, seconds: int) -> None:
    time.sleep(0.5)  # sourcing from leaf to hub is asynchronous
    world.watched = bus.watch(world.ep(who), timeout_s=seconds, poll_s=0.1)


@when(parsers.parse('"{who}" leaves'))
def _leaves(world: World, who: str) -> None:
    bus.leave(world.ep(who))


@when(parsers.parse('"{who}" sets "{key}" to "{value}"'))
def _sets(world: World, who: str, key: str, value: str) -> None:
    bus.set_state(world.ep(who), key, value)


@when(parsers.parse('two writers set "{key}" from the same revision'))
def _race(world: World, key: str) -> None:
    async def race() -> None:
        async with connect(bus.settings()) as nb:
            _, rev = await nb.state_get(key)
            assert await nb.state_put(key, b"first", rev)
            assert not await nb.state_put(key, b"second", rev)  # stale: must re-read

    asyncio.run(race())
    bus.set_state(world.ep("builder"), key, "second")  # the retry path re-reads and lands


def _drained(world: World, who: str) -> list[str]:
    deadline = time.monotonic() + 5
    got: list[str] = []
    while time.monotonic() < deadline:
        got += [e.body for e in bus.drain(world.ep(who), wait_s=0.3)]
        if got:
            time.sleep(0.5)
            got += [e.body for e in bus.drain(world.ep(who), wait_s=0.3)]
            return got
    return got


@then(parsers.re(r'^"(?P<who>[^"]+)" drains "(?P<body>[^"]+)"$'))
def _drains(world: World, who: str, body: str) -> None:
    assert _drained(world, who) == [body]


@then(parsers.parse('"{who}" drains "{first}" then "{second}"'))
def _drains_two(world: World, who: str, first: str, second: str) -> None:
    assert _drained(world, who) == [first, second]


@then(parsers.parse('draining "{who}" again yields nothing'))
def _empty(world: World, who: str) -> None:
    time.sleep(0.5)
    assert bus.drain(world.ep(who), wait_s=0.3) == ()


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


@then(parsers.parse('getting "{key}" yields "{value}"'))
def _get(world: World, key: str, value: str) -> None:
    assert bus.get(key) == value


@then(parsers.parse('both writes are reflected in the history of "{key}"'))
def _history(world: World, key: str) -> None:
    async def history() -> tuple[bytes, ...]:
        async with connect(bus.settings()) as nb:
            return await nb.state_history(key)

    assert asyncio.run(history()) == (b"first", b"second")
