"""Resource-oriented bus actions: join, leave, subscribe, publish, send, drain, watch, state."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from tau.adapters.bus_nats import BusSettings, NatsBus, connect
from tau.adapters.config import config
from tau.adapters.terminal_rex import RexTerminal
from tau.contracts.bus import BusError
from tau.contracts.terminal import Terminal
from tau.domain.bus import (
    Envelope,
    Json,
    canonical_json,
    direct_topic,
    merge_patch,
    new_message_id,
    parse_member,
    state_changed,
    state_event_id,
)

MAX_STATE_RETRIES = 16


def settings() -> BusSettings:
    domain = config.get("bus.domain")
    if not domain:
        raise BusError("bus.domain is not set (TAU_BUS_DOMAIN): this machine's NATS leaf domain")
    return BusSettings(
        url=config.get("bus.url"),
        user=config.get("bus.user"),
        password=config.get("bus.password"),
        domain=domain,
        hub_domain=config.get("bus.hub_domain"),
        max_bytes=int(config.get("bus.max_bytes")),
        max_msgs=int(config.get("bus.max_msgs")),
    )


def me(host: Terminal | None = None) -> str:
    """This pane's member, from its terminal (Rex unless another is given)."""
    return parse_member((host or RexTerminal()).identity())


def _run[T](action: Callable[[NatsBus], Awaitable[T]]) -> T:
    async def go() -> T:
        async with connect(settings()) as bus:
            return await action(bus)

    return asyncio.run(go())


def join(member: str, label: str | None, host: Terminal | None = None) -> None:
    """Make this pane a member: its own topic, an optional unique label, the Rex block label."""

    async def go(bus: NatsBus) -> None:
        topics = [f"member.{member}"]
        if label is not None:
            topics.append(direct_topic(label))
            holder = await bus.claim_label(label, member)
            if holder is not None:
                raise BusError(f"label {label!r} is already held by member {holder}")
        for topic in topics:
            await bus.subscribe(member, topic)

    _run(go)
    if label is not None:
        (host or RexTerminal()).rename(label)


def leave(member: str) -> None:
    async def go(bus: NatsBus) -> None:
        for topic in await bus.subscriptions(member):
            await bus.unsubscribe(member, topic)
        await bus.release_labels(member)

    _run(go)


def subscribe(member: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.subscribe(member, topic)
        if topic.startswith("state."):  # a late subscriber gets the current value at once
            value, _ = await bus.state_get(topic.removeprefix("state."))
            if value is not None:
                await bus.publish(_envelope(f"member.{member}", member, value.decode()))

    _run(go)


def unsubscribe(member: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.unsubscribe(member, topic)

    _run(go)


def subscriptions(member: str) -> tuple[str, ...]:
    return _run(lambda bus: bus.subscriptions(member))


def _envelope(topic: str, publisher: str, body: str, hops: int = 0) -> Envelope:
    return Envelope(new_message_id(), topic, publisher, datetime.now(tz=UTC), hops, body)


def publish(publisher: str, topic: str, body: str, *, hops: int = 0) -> Envelope:
    env = _envelope(topic, publisher, body, hops)
    _run(lambda bus: bus.publish(env))
    return env


def send(publisher: str, target: str, body: str) -> Envelope:
    """A direct message: fails, naming the target, when no member subscribes to it."""
    topic = direct_topic(target)

    async def go(bus: NatsBus) -> Envelope:
        if not await bus.subscribers(topic):
            raise BusError(f"no member is subscribed to {target!r}")
        env = _envelope(topic, publisher, body)
        await bus.publish(env)
        return env

    return _run(go)


def drain(
    member: str,
    *,
    wait_s: float = 0.5,
    on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
) -> tuple[Envelope, ...]:
    """Take pending messages for the member (at-least-once; handlers must be idempotent)."""

    async def go(bus: NatsBus) -> tuple[Envelope, ...]:
        await _reconcile_state_events(bus)
        return await bus.fetch(member, timeout=max(wait_s, 0.1), on_messages=on_messages)

    return _run(go)


def watch(member: str, *, timeout_s: float, poll_s: float = 2.0) -> bool:
    """Poll the member's pending count (ADR-0005): True when messages wait, False on timeout."""

    async def go(bus: NatsBus) -> bool:
        deadline = time.monotonic() + timeout_s
        while True:
            await _reconcile_state_events(bus)
            if await bus.waiting(member):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(poll_s)

    return _run(go)


def _unwrap_state(raw: bytes) -> tuple[str, str]:
    """Return `(publisher, canonical_value_json)` from a wrapped or legacy `bus_state` entry."""
    parsed: Json = json.loads(raw.decode())
    if (
        isinstance(parsed, dict)
        and set(parsed) == {"by", "value"}
        and isinstance(parsed["by"], str)
    ):
        return parsed["by"], canonical_json(parsed["value"])
    return "state", canonical_json(parsed)


def get(key: str) -> str | None:
    value, _ = _run(lambda bus: bus.state_get(key))
    if value is None:
        return None
    _, body = _unwrap_state(value)
    return body


def _parse(raw: str, what: str) -> Json:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as err:
        raise BusError(f"{what} is not JSON: {raw!r}") from err


def _state_envelope(key: str, publisher: str, body: str, revision: int) -> Envelope:
    return Envelope(
        state_event_id(key, revision),
        f"state.{key}",
        publisher,
        datetime.now(tz=UTC),
        0,
        body,
        revision=revision,
    )


async def _reconcile_state_events(bus: NatsBus) -> None:
    """Incrementally publish `bus_state` revisions past the watermark with ONE ordered consumer."""
    watermark, wm_rev = await bus.state_watermark_get()
    entries = await bus.state_revisions_since(watermark)
    if not entries:
        return
    highest = watermark
    for key, raw, seq in entries:
        publisher, body = _unwrap_state(raw)
        env = _state_envelope(key, publisher, body, seq)
        await bus.publish(env, transport_id=env.id)
        highest = max(highest, seq)
    if highest > watermark:
        await bus.state_watermark_advance(highest, wm_rev)


def set_state(
    publisher: str,
    key: str,
    patch: str,
    *,
    max_retries: int = MAX_STATE_RETRIES,
) -> bool:
    """Apply a JSON Merge Patch under bounded CAS; publish with KV revision as event identity.

    A stale write re-reads and re-applies the patch, so concurrent updates to different fields
    both land (model-0007 invariant 2). Raises BusError if `max_retries` is exhausted.
    """
    change = _parse(patch, "patch")

    async def go(bus: NatsBus) -> bool:
        for _ in range(max_retries):
            current, revision = await bus.state_get(key)
            before_json = None if current is None else _unwrap_state(current)[1]
            before = None if before_json is None else _parse(before_json, f"stored {key!r}")
            new_val = merge_patch(before, change)
            new_body = canonical_json(new_val)
            if not state_changed(
                None if before_json is None else before_json.encode(), new_body.encode()
            ):
                return False
            wrapped = canonical_json({"by": publisher, "value": new_val}).encode()
            new_rev = await bus.state_put(key, wrapped, revision)
            if new_rev is not None:
                env = _state_envelope(key, publisher, new_body, new_rev)
                await bus.publish(env, transport_id=env.id)
                return True
        raise BusError(f"set_state({key!r}) exceeded {max_retries} CAS retries")

    return _run(go)
