"""Resource-oriented bus actions: join, leave, subscribe, publish, send, drain, watch, state."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from tau.adapters.bus_nats import BusSettings, NatsBus, connect
from tau.adapters.config import config
from tau.adapters.pane_rex import RexPane
from tau.contracts.bus import BusError
from tau.contracts.pane import PaneHost
from tau.domain.bus import (
    Envelope,
    Json,
    canonical_json,
    direct_topic,
    merge_patch,
    parse_endpoint,
    state_changed,
)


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
    )


def me(host: PaneHost | None = None) -> str:
    """This pane's endpoint, from its pane host (Rex unless another is given)."""
    return parse_endpoint((host or RexPane()).identity())


def _new_id() -> str:
    return f"{time.time_ns():020d}{secrets.token_hex(4)}"


def _run[T](action: Callable[[NatsBus], Awaitable[T]]) -> T:
    async def go() -> T:
        async with connect(settings()) as bus:
            return await action(bus)

    return asyncio.run(go())


def join(endpoint: str, label: str | None, host: PaneHost | None = None) -> None:
    """Make this pane an endpoint: its own topic, an optional unique label, the Rex block label."""

    async def go(bus: NatsBus) -> None:
        topics = [f"block.{endpoint}"]
        if label is not None:
            topics.append(direct_topic(label))
            holder = await bus.claim_label(label, endpoint)
            if holder is not None:
                raise BusError(f"label {label!r} is already held by endpoint {holder}")
        for topic in topics:
            await bus.subscribe(endpoint, topic)

    _run(go)
    if label is not None:
        (host or RexPane()).rename(label)


def leave(endpoint: str) -> None:
    async def go(bus: NatsBus) -> None:
        for topic in await bus.subscriptions(endpoint):
            await bus.unsubscribe(endpoint, topic)
        await bus.release_labels(endpoint)

    _run(go)


def subscribe(endpoint: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.subscribe(endpoint, topic)
        if topic.startswith("state."):  # a late subscriber gets the current value at once
            value, _ = await bus.state_get(topic.removeprefix("state."))
            if value is not None:
                await bus.publish(_envelope(f"block.{endpoint}", endpoint, value.decode()))

    _run(go)


def unsubscribe(endpoint: str, topic: str) -> None:
    async def go(bus: NatsBus) -> None:
        await bus.unsubscribe(endpoint, topic)

    _run(go)


def subscriptions(endpoint: str) -> tuple[str, ...]:
    return _run(lambda bus: bus.subscriptions(endpoint))


def _envelope(topic: str, publisher: str, body: str, hops: int = 0) -> Envelope:
    return Envelope(_new_id(), topic, publisher, datetime.now(tz=UTC), hops, body)


def publish(publisher: str, topic: str, body: str, *, hops: int = 0) -> Envelope:
    env = _envelope(topic, publisher, body, hops)
    _run(lambda bus: bus.publish(env))
    return env


def send(publisher: str, target: str, body: str) -> Envelope:
    """A direct message: fails, naming the target, when no endpoint subscribes to it."""
    topic = direct_topic(target)

    async def go(bus: NatsBus) -> Envelope:
        if not await bus.subscribers(topic):
            raise BusError(f"no endpoint is subscribed to {target!r}")
        env = _envelope(topic, publisher, body)
        await bus.publish(env)
        return env

    return _run(go)


def drain(endpoint: str, *, wait_s: float = 0.5) -> tuple[Envelope, ...]:
    """Take every message delivered to the endpoint, each at most once (model-0007)."""
    return _run(lambda bus: bus.fetch(endpoint, timeout=max(wait_s, 0.1)))


def watch(endpoint: str, *, timeout_s: float, poll_s: float = 2.0) -> bool:
    """Poll the endpoint's pending count (ADR-0005): True when messages wait, False on timeout."""

    async def go(bus: NatsBus) -> bool:
        deadline = time.monotonic() + timeout_s
        while True:
            if await bus.waiting(endpoint):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(poll_s)

    return _run(go)


def get(key: str) -> str | None:
    value, _ = _run(lambda bus: bus.state_get(key))
    return None if value is None else value.decode()


def _parse(raw: str, what: str) -> Json:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as err:
        raise BusError(f"{what} is not JSON: {raw!r}") from err


def set_state(publisher: str, key: str, patch: str) -> bool:
    """Apply a JSON Merge Patch under compare-and-set; publish the whole value only on change.

    A stale write re-reads and re-applies the patch, so concurrent updates to different fields
    both land (model-0007 invariant 2).
    """
    change = _parse(patch, "patch")

    async def go(bus: NatsBus) -> bool:
        while True:
            current, revision = await bus.state_get(key)
            before = None if current is None else _parse(current.decode(), f"stored {key!r}")
            new = canonical_json(merge_patch(before, change)).encode()
            if not state_changed(current, new):
                return False
            if await bus.state_put(key, new, revision):
                await bus.publish(_envelope(f"state.{key}", publisher, new.decode()))
                return True

    return _run(go)
