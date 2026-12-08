"""NATS JetStream bus transport (ADR-0006).

Publishes land in this machine's leaf stream `BUS_<domain>` (so they succeed while the hub is
down); the hub's stream `BUS` sources every leaf's stream; endpoints consume from the hub through
the leaf's one persistent connection. Labels, taken ids and tracked state are hub key-value
buckets, written with create or compare-and-set.
"""

# nats-py leaves many keyword parameters unannotated; this adapter is the only module that
# imports it (import-linter contract), so its partially-unknown member types stop here.
# pyright: reportUnknownMemberType=false

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

import nats
from nats.aio.client import Client
from nats.js.api import (
    AckPolicy,
    ConsumerConfig,
    DeliverPolicy,
    ExternalStream,
    KeyValueConfig,
    StorageType,
    StreamConfig,
    StreamSource,
)
from nats.js.client import JetStreamContext
from nats.js.errors import (
    BucketNotFoundError,
    KeyNotFoundError,
    KeyWrongLastSequenceError,
    NotFoundError,
)
from nats.js.kv import KeyValue

from tau.domain.bus import Envelope, subject_matches

HUB_STREAM = "BUS"
PREFIX = "bus."
SEEN_TTL_S = 30 * 24 * 3600


@dataclass(frozen=True, slots=True)
class BusSettings:
    url: str
    user: str
    password: str
    domain: str  # this machine's leaf JetStream domain
    hub_domain: str


class NatsBus:
    """One connection to the local leaf, with JetStream contexts for the leaf and the hub."""

    def __init__(self, nc: Client, settings: BusSettings) -> None:
        self._nc = nc
        self._s = settings
        self._leaf: JetStreamContext = nc.jetstream(domain=settings.domain)
        self._hub: JetStreamContext = nc.jetstream(domain=settings.hub_domain)

    async def _bucket(self, name: str, *, history: int = 1, ttl: float | None = None) -> KeyValue:
        try:
            return await self._hub.key_value(name)
        except BucketNotFoundError:
            config = KeyValueConfig(bucket=name, history=history, ttl=ttl, storage=StorageType.FILE)
            return await self._hub.create_key_value(config)

    async def ensure(self) -> None:
        """Create this leaf's stream and make the hub's stream source it (idempotent)."""
        local = f"{HUB_STREAM}_{self._s.domain}"
        try:
            await self._leaf.stream_info(local)
        except NotFoundError:
            await self._leaf.add_stream(StreamConfig(name=local, subjects=[f"{PREFIX}>"]))
        source = StreamSource(name=local, external=ExternalStream(api=f"$JS.{self._s.domain}.API"))
        try:
            hub = (await self._hub.stream_info(HUB_STREAM)).config
        except NotFoundError:
            await self._hub.add_stream(StreamConfig(name=HUB_STREAM, sources=[source]))
            return
        if all(s.name != local for s in hub.sources or []):
            hub.sources = [*(hub.sources or []), source]
            await self._hub.update_stream(hub)

    async def publish(self, env: Envelope, *, transport_id: str | None = None) -> None:
        headers = {"Nats-Msg-Id": transport_id or env.id}
        await self._leaf.publish(f"{PREFIX}{env.topic}", env.encode(), headers=headers)

    async def set_subscriptions(self, endpoint: str, topics: tuple[str, ...]) -> None:
        if not topics:
            with suppress(NotFoundError):
                await self._hub.delete_consumer(HUB_STREAM, endpoint)
            return
        config = ConsumerConfig(
            durable_name=endpoint,
            filter_subjects=[f"{PREFIX}{t}" for t in topics],
            ack_policy=AckPolicy.EXPLICIT,
            deliver_policy=DeliverPolicy.NEW,
        )
        await self._hub.add_consumer(HUB_STREAM, config)

    async def subscriptions(self, endpoint: str) -> tuple[str, ...]:
        try:
            info = await self._hub.consumer_info(HUB_STREAM, endpoint)
        except NotFoundError:
            return ()
        return tuple(f.removeprefix(PREFIX) for f in info.config.filter_subjects or [])

    async def subscribers(self, topic: str) -> tuple[str, ...]:
        subject = f"{PREFIX}{topic}"
        return tuple(
            info.name
            for info in await self._hub.consumers_info(HUB_STREAM)
            if any(subject_matches(f, subject) for f in info.config.filter_subjects or [])
        )

    async def waiting(self, endpoint: str) -> int:
        try:
            return (await self._hub.consumer_info(HUB_STREAM, endpoint)).num_pending or 0
        except NotFoundError:
            return 0

    async def fetch(self, endpoint: str, *, timeout: float) -> tuple[Envelope, ...]:
        """Take every pending message once: ack each, skip any id taken before."""
        sub = await self._hub.pull_subscribe_bind(endpoint, HUB_STREAM)
        seen = await self._bucket("bus_seen", ttl=SEEN_TTL_S)
        taken: list[Envelope] = []
        try:
            msgs = await sub.fetch(batch=256, timeout=timeout)
        except TimeoutError:
            msgs = []
        for msg in msgs:
            env = Envelope.decode(msg.data)
            try:
                await seen.create(f"{endpoint}.{env.id}", b"1")
                taken.append(env)
            except KeyWrongLastSequenceError:
                pass  # model-0007 invariant 1: taken before, redelivered after the dedupe window
            await msg.ack()
        await sub.unsubscribe()
        return tuple(taken)

    async def claim_label(self, label: str, endpoint: str) -> str | None:
        """Claim a label; return the endpoint already holding it, if any."""
        labels = await self._bucket("bus_labels")
        try:
            await labels.create(label, endpoint.encode())
        except KeyWrongLastSequenceError:
            holder = (await labels.get(label)).value or b""
            return None if holder.decode() == endpoint else holder.decode()
        return None

    async def release_labels(self, endpoint: str) -> None:
        labels = await self._bucket("bus_labels")
        try:
            keys = await labels.keys()
        except NotFoundError:
            return
        for key in keys:
            if (await labels.get(key)).value == endpoint.encode():
                await labels.purge(key)

    async def state_get(self, key: str) -> tuple[bytes | None, int]:
        state = await self._bucket("bus_state", history=16)
        try:
            entry = await state.get(key)
        except KeyNotFoundError:
            return None, 0
        return entry.value, entry.revision or 0

    async def state_put(self, key: str, value: bytes, revision: int) -> bool:
        """Compare-and-set: False when the key moved past `revision` (re-read and retry)."""
        state = await self._bucket("bus_state", history=16)
        try:
            if revision == 0:
                await state.create(key, value)
            else:
                await state.update(key, value, last=revision)
        except KeyWrongLastSequenceError:
            return False
        return True

    async def state_history(self, key: str) -> tuple[bytes, ...]:
        state = await self._bucket("bus_state", history=16)
        return tuple(e.value or b"" for e in await state.history(key))


@asynccontextmanager
async def connect(settings: BusSettings) -> AsyncGenerator[NatsBus]:
    nc = await nats.connect(
        settings.url, user=settings.user or None, password=settings.password or None
    )
    try:
        bus = NatsBus(nc, settings)
        await bus.ensure()
        yield bus
    finally:
        await nc.close()
