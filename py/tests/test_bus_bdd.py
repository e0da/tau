"""Executable pytest-bdd bindings for docs/specs/bus.feature, against a real NATS hub and leaf."""
# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import asyncio
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import nats
import pytest
from conftest import free_port, nats_starts, serve, start_cluster
from pytest_bdd import given, parsers, scenarios, then, when
from typeid import TypeID

from tau import composition
from tau.adapters import env
from tau.adapters.bus.nats import NatsBus, connect
from tau.app.bus import member as bus_member
from tau.composition import actions
from tau.contracts.bus import BusError, Envelope, Subscription
from tau.testing.fakes.terminal import FakeTerminal

pytestmark = pytest.mark.integration


REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "bus.feature"))


def test_nats_cluster_starts_once_per_session(nats_cluster: str) -> None:
    assert nats_cluster.startswith("nats://")
    assert nats_starts["starts"] == 1


class _BridgeRefusedError(RuntimeError):
    """Raised inside on_messages so NATS leaves messages un-ACKed on native refusal."""


class _BridgeTarget:
    def __init__(
        self, thread: str, endpoint: str, state: str, turn: str | None, composer_writes: list[str]
    ) -> None:
        self.thread = thread
        self.endpoint = endpoint
        self.state = state
        self.turn = turn
        self.rearmed = True
        self.composer_writes = composer_writes
        self.alarm = False
        self.events: list[tuple[str, str]] = []
        self.native_calls: list[tuple[str, str, str, str | None, str]] = []


class World:
    def __init__(self) -> None:
        self.members: dict[str, str] = {}  # "alpha" -> uuid
        self.labels: dict[str, str] = {}  # label -> uuid
        self.error: BusError | None = None
        self.watched: bool | None = None
        self.last_env: Envelope | None = None
        self.bridges: dict[str, _BridgeTarget] = {}
        self.composer_writes: dict[str, list[str]] = {}

    def ep(self, name: str) -> str:
        return self.labels.get(name) or self.members[name]


@pytest.fixture
def world() -> World:
    return World()


def _join(world: World, name: str, label: str) -> None:
    member = world.members.setdefault(name, str(TypeID(prefix="member")))

    async def go() -> None:
        async with composition.bus() as port:
            await bus_member.join(member, label, bus=port, terminal=FakeTerminal(uuid4()))

    asyncio.run(go())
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
        actions.bus_subscription_create(world.ep(who), topic)


@given(parsers.parse('"{who}" subscribes to "{topic}"'))
def _subscribes(world: World, who: str, topic: str) -> None:
    actions.bus_subscription_create(world.ep(who), topic)


@when(parsers.parse('"{who}" sends "{body}" to "{target}"'))
def _sends(world: World, who: str, body: str, target: str) -> None:
    try:
        world.last_env = actions.bus_message_send(world.ep(who), target, body)
    except BusError as err:
        world.error = err


@when(parsers.parse('"{who}" publishes "{body}" to "{topic}"'))
def _publishes(world: World, who: str, body: str, topic: str) -> None:
    world.last_env = actions.bus_message_publish(world.ep(who), topic, body)


@when("the transport redelivers it after its dedupe window")
def _redeliver(world: World) -> None:
    env_ = world.last_env
    assert env_ is not None

    async def again() -> None:
        async with connect(composition.bus_settings()) as nb:
            await nb.publish(env_, transport_id=f"{env_.id}-after-window")

    asyncio.run(again())


@when(parsers.parse('"{who}" watches with a {seconds:d} second timeout'))
def _watches(world: World, who: str, seconds: int) -> None:
    world.watched = actions.bus_inbox_watch(world.ep(who), timeout_s=max(seconds, 1.0), poll_s=0.02)


@when(parsers.parse('"{who}" leaves'))
def _leaves(world: World, who: str) -> None:
    actions.bus_member_leave(world.ep(who))


@when(parsers.re(r"^\"(?P<who>[^\"]+)\" updates \"(?P<key>[^\"]+)\" with '(?P<patch>[^']+)'$"))
def _updates(world: World, who: str, key: str, patch: str) -> None:
    actions.bus_state_update(world.ep(who), key, patch)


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
    actions.bus_state_update(world.ep(who), key, patch)
    assert fired, "the other writer never ran"


@when(parsers.parse('"{who}" subscribes to "{first}" while it also subscribes to "{second}"'))
def _subscribes_racing(
    world: World, who: str, first: str, second: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If subscribing reads the subscription list, the second subscribe runs inside that read."""
    member = world.ep(who)
    original = NatsBus.subscriptions
    fired: list[bool] = []

    async def interleaved(self: NatsBus) -> tuple[Subscription, ...]:
        seen = await original(self)
        if not fired:
            fired.append(True)
            other = threading.Thread(target=actions.bus_subscription_create, args=(member, second))
            other.start()
            other.join()
        return seen

    monkeypatch.setattr(NatsBus, "subscriptions", interleaved)
    actions.bus_subscription_create(member, first)
    monkeypatch.setattr(NatsBus, "subscriptions", original)
    if not fired:  # subscribing never reads the list, so there is no window to race in
        actions.bus_subscription_create(member, second)


@then(parsers.parse('the subscriptions of "{who}" include "{first}" and "{second}"'))
def _subscriptions_hold(world: World, who: str, first: str, second: str) -> None:
    assert {first, second} <= set(actions.bus_subscription_list(world.ep(who)))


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
        batch = [e.body for e in actions.bus_inbox_drain(world.ep(who), wait_s=0.05)]
        if batch:
            got.extend(batch)
        else:
            time.sleep(0.02)
    # Always drain once more to catch unexpected duplicate deliveries
    got.extend(e.body for e in actions.bus_inbox_drain(world.ep(who), wait_s=0.05))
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
    assert actions.bus_inbox_drain(world.ep(who), wait_s=0.05) == ()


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
    assert actions.bus_state_get(key) == value


def test_cluster_startup_retries_on_port_collision(tmp_path: Path) -> None:
    """Reserving the first port forces a bind collision; start_cluster retries with fresh ports."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        reserved.listen(1)
        busy_port = int(reserved.getsockname()[1])
        calls = 0

        def colliding_port() -> int:
            nonlocal calls
            calls += 1
            return busy_port if calls == 1 else free_port()

        hub, node, leaf_port = start_cluster(tmp_path, port_fn=colliding_port)
        try:
            assert hub.poll() is None
            assert node.poll() is None
            assert leaf_port != busy_port
            assert calls > 3
        finally:
            for proc in (node, hub):
                proc.terminate()
                proc.wait(timeout=10)


@pytest.fixture
def servers() -> Iterator[list[subprocess.Popen[bytes]]]:
    procs: list[subprocess.Popen[bytes]] = []
    yield procs
    for proc in reversed(procs):
        proc.terminate()
        proc.wait(timeout=10)


@given(
    parsers.parse('this host\'s bus settings name the leaf domain "{domain}"'),
    target_fixture="host_env",
)
def _host_settings(tmp_path: Path, domain: str) -> Iterator[dict[str, str]]:
    leaf_port, link_port = free_port(), free_port()
    settings = {
        "TAU_BUS_DOMAIN": domain,
        "TAU_BUS_URL": f"nats://127.0.0.1:{leaf_port}",
        "TAU_BUS_HUB_URL": f"nats-leaf://127.0.0.1:{link_port}",
        "TAU_BUS_HUB_LEAF_LISTEN": f"127.0.0.1:{link_port}",
        "TAU_BUS_STORE_DIR": str(tmp_path / "store"),
    }
    with env.scope(settings):
        yield settings


@when('its hub and leaf start from what "tau bus server render" prints')
def _start_rendered(
    tmp_path: Path, host_env: dict[str, str], servers: list[subprocess.Popen[bytes]]
) -> None:
    for role in ("hub", "leaf"):
        conf = tmp_path / f"{role}.conf"
        conf.write_text(actions.bus_server_render(role, composition.bus_server_settings()))
        servers.append(serve(conf))


@then("a client of the leaf reaches the hub's JetStream domain")
def _leaf_reaches_hub(host_env: dict[str, str]) -> None:
    async def reachable() -> bool:
        nc = await nats.connect(host_env["TAU_BUS_URL"])
        try:
            for _ in range(100):
                try:
                    await nc.jetstream(domain="hub").account_info()
                    return True
                except Exception:  # the leaf link is still coming up
                    await asyncio.sleep(0.05)
            return False
        finally:
            await nc.close()

    assert asyncio.run(reachable())


def _deliver_native(target: _BridgeTarget, body: str) -> None:
    if target.state == "active":
        assert target.turn is not None
        target.native_calls.append(
            ("turn/steer", target.endpoint, target.thread, target.turn, body)
        )
        target.events.append(("native", "turn/steer"))
        return
    if target.state == "stale_turn":
        assert target.turn is not None
        target.events.append(("native_rejected", f"stale_turn:{target.turn}"))
        target.state = "idle"
        target.turn = None
        target.events.append(("frontier_reread", "idle"))
    if target.state == "idle":
        target.state = "active"
        target.native_calls.append(("turn/start", target.endpoint, target.thread, None, body))
        target.events.append(("native", "turn/start"))
        return
    target.alarm = True
    raise _BridgeRefusedError(f"refused native wake on {target.endpoint}: {target.state}")


def _run_bridge_cycle(world: World, who: str) -> None:
    target = world.bridges[who]
    member = world.ep(who)
    if not actions.bus_inbox_watch(member, timeout_s=1.0, poll_s=0.02):
        return
    target.events.append(("watcher_exit", who))
    target.rearmed = False

    def _on_messages(batch: tuple[Envelope, ...]) -> None:
        for env_ in batch:
            _deliver_native(target, env_.body)

    try:
        drained = actions.bus_inbox_drain(member, wait_s=0.05, on_messages=_on_messages)
    except _BridgeRefusedError:
        return
    for env_ in drained:
        target.events.append(("drain_ack", env_.body))
    target.rearmed = True


@given(
    parsers.re(
        r'^"(?P<who>[^"]+)" is bound to native harness "[^"]+" '
        r'thread "(?P<thread>[^"]+)" on owning endpoint "(?P<endpoint>[^"]+)" '
        r'in state "(?P<state>[^"]+)"(?: with turn "(?P<turn>[^"]+)")?$'
    )
)
def _bind_bridge(
    world: World, who: str, thread: str, endpoint: str, state: str, turn: str | None
) -> None:
    writes = world.composer_writes.setdefault(who, [])
    world.bridges[who] = _BridgeTarget(thread, endpoint, state, turn, writes)


@when(parsers.parse('"{who}" sends "{body}" to "{target}" while its watcher is down'))
def _send_while_down(world: World, who: str, body: str, target: str) -> None:
    world.bridges[target].rearmed = False
    world.last_env = actions.bus_message_send(world.ep(who), target, body)


@when(parsers.parse('the native bridge runs one wake/steer cycle for "{who}"'))
def _bridge_cycle(world: World, who: str) -> None:
    _run_bridge_cycle(world, who)


@when(
    parsers.parse(
        'the watcher restarts and the native bridge runs one wake/steer cycle for "{who}"'
    )
)
def _watcher_restarts_cycle(world: World, who: str) -> None:
    world.bridges[who].rearmed = True
    _run_bridge_cycle(world, who)


@then(
    parsers.parse(
        'the bridge for "{who}" records separate watcher_exit, native "{method}", '
        'and drain ACK for "{body}"'
    )
)
def _assert_separate_milestones(world: World, who: str, method: str, body: str) -> None:
    target = world.bridges[who]
    kinds = [kind for kind, _ in target.events]
    assert kinds == ["watcher_exit", "native", "drain_ack"]
    assert ("native", method) in target.events
    assert ("drain_ack", body) in target.events
    expected_turn = target.turn if method == "turn/steer" else None
    assert target.native_calls == [(method, target.endpoint, target.thread, expected_turn, body)]


@then(
    parsers.parse(
        'the bridge for "{who}" records stale-turn rejection, frontier re-read, '
        'native "{method}", and drain ACK for "{body}"'
    )
)
def _assert_stale_turn_fallback(world: World, who: str, method: str, body: str) -> None:
    target = world.bridges[who]
    kinds = [kind for kind, _ in target.events]
    assert kinds == ["watcher_exit", "native_rejected", "frontier_reread", "native", "drain_ack"]
    assert ("native", method) in target.events
    assert ("drain_ack", body) in target.events
    assert target.native_calls == [(method, target.endpoint, target.thread, None, body)]


@then(parsers.parse('the bridge for "{who}" records native delivery count {count:d} for "{body}"'))
def _assert_delivery_count(world: World, who: str, count: int, body: str) -> None:
    target = world.bridges[who]
    matching = [call for call in target.native_calls if call[4] == body]
    assert len(matching) == count


@then(
    parsers.parse(
        'the bridge for "{who}" refuses native wake with an alarm and zero native start/steer calls'
    )
)
def _assert_refused_with_alarm(world: World, who: str) -> None:
    target = world.bridges[who]
    assert target.alarm is True
    assert target.native_calls == []
    assert [kind for kind, _ in target.events] == ["watcher_exit"]


@then(parsers.parse('"{who}" is rearmed with no terminal composer injection'))
def _assert_rearmed_no_composer(world: World, who: str) -> None:
    target = world.bridges[who]
    assert target.rearmed is True
    assert target.composer_writes == []


@then(parsers.parse('"{who}" still has "{body}" undrained with no terminal composer injection'))
def _assert_undrained_no_composer(world: World, who: str, body: str) -> None:
    target = world.bridges[who]
    assert target.composer_writes == []
    assert _drained(world, who, expected_count=1) == [body]
