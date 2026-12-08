"""NATS JetStream bus transport (ADR-0006).

Publishes land in this machine's leaf stream `BUS_<domain>` (so they succeed while the hub is
down); the hub's stream `BUS` sources every leaf's stream; members consume from the hub through
the leaf's one persistent connection. Labels, taken ids and tracked state are hub key-value
buckets, written with create or compare-and-set.
"""

# nats-py leaves many keyword parameters unannotated; this adapter is the only module that
# imports it (import-linter contract), so its partially-unknown member types stop here.
# pyright: reportUnknownMemberType=false

from __future__ import annotations

import hashlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

import nats
from nats.aio.client import Client
from nats.aio.msg import Msg
from nats.js.api import (
    AckPolicy,
    ConsumerConfig,
    ConsumerInfo,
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

    @staticmethod
    def _consumer(member: str, topic: str) -> str:
        """One durable consumer per subscription: `<member>_<hash of its topic>`."""
        return f"{member}_{hashlib.sha256(topic.encode()).hexdigest()[:16]}"

    async def _consumers(self) -> list[ConsumerInfo]:
        return list(await self._hub.consumers_info(HUB_STREAM))

    async def subscribe(self, member: str, topic: str, *, replay_last: bool = False) -> None:
        """Create the topic's consumer: one atomic operation, idempotent (model-0007 inv. 3).

        With `replay_last`, it starts at the last message on each matching subject, then new ones.
        """
        config = ConsumerConfig(
            durable_name=self._consumer(member, topic),
            filter_subject=f"{PREFIX}{topic}",
            ack_policy=AckPolicy.EXPLICIT,
            deliver_policy=DeliverPolicy.LAST_PER_SUBJECT if replay_last else DeliverPolicy.NEW,
        )
        await self._hub.add_consumer(HUB_STREAM, config)

    async def unsubscribe(self, member: str, topic: str) -> None:
        with suppress(NotFoundError):
            await self._hub.delete_consumer(HUB_STREAM, self._consumer(member, topic))

    async def subscriptions(self, member: str) -> tuple[str, ...]:
        return tuple(
            (info.config.filter_subject or "").removeprefix(PREFIX)
            for info in await self._consumers()
            if info.name.startswith(f"{member}_")
        )

    async def subscribers(self, topic: str) -> tuple[str, ...]:
        subject = f"{PREFIX}{topic}"
        return tuple(
            dict.fromkeys(
                info.name.rsplit("_", 1)[0]
                for info in await self._consumers()
                if subject_matches(info.config.filter_subject or "", subject)
            )
        )

    async def waiting(self, member: str) -> int:
        return sum(
            info.num_pending or 0
            for info in await self._consumers()
            if info.name.startswith(f"{member}_")
        )

    async def fetch(self, member: str, *, timeout: float) -> tuple[Envelope, ...]:
        """Take every pending message once, across the member's consumers, oldest first.

        A message two of its topics match arrives twice and is taken once (`bus_seen`); each
        consumer is read until it is empty.
        """
        seen = await self._bucket("bus_seen", ttl=SEEN_TTL_S)
        pending = [
            info.name
            for info in await self._consumers()
            if info.name.startswith(f"{member}_") and info.num_pending
        ]  # an empty consumer would only cost a fetch timeout
        taken: list[Envelope] = []
        for consumer in pending:
            for msg in await self._read_all(consumer, timeout):
                env = Envelope.decode(msg.data)
                if await self._take_once(seen, member, env):
                    taken.append(env)
                await msg.ack()
        return tuple(sorted(taken, key=lambda env: env.id))

    async def _read_all(self, consumer: str, timeout: float) -> list[Msg]:
        """Every message waiting on one consumer: fetch batches until one times out."""
        sub = await self._hub.pull_subscribe_bind(consumer, HUB_STREAM)
        msgs: list[Msg] = []
        try:
            while batch := await self._batch(sub, timeout):
                msgs.extend(batch)
        finally:
            await sub.unsubscribe()
        return msgs

    @staticmethod
    async def _batch(sub: JetStreamContext.PullSubscription, timeout: float) -> list[Msg]:
        try:
            return await sub.fetch(batch=256, timeout=timeout)
        except TimeoutError:
            return []  # the consumer is empty

    @staticmethod
    async def _take_once(seen: KeyValue, member: str, env: Envelope) -> bool:
        """Record the id as taken; False if it was taken before (model-0007 invariant 1)."""
        try:
            await seen.create(f"{member}.{env.id}", b"1")
        except KeyWrongLastSequenceError:
            return False  # a redelivery, or a delivery through another of its topics
        return True

    async def claim_label(self, label: str, member: str) -> str | None:
        """Claim a label; return the member already holding it, if any."""
        labels = await self._bucket("bus_labels")
        try:
            await labels.create(label, member.encode())
        except KeyWrongLastSequenceError:
            holder = (await labels.get(label)).value or b""
            return None if holder.decode() == member else holder.decode()
        return None

    async def release_labels(self, member: str) -> None:
        labels = await self._bucket("bus_labels")
        try:
            keys = await labels.keys()
        except NotFoundError:
            return
        for key in keys:
            if (await labels.get(key)).value == member.encode():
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
