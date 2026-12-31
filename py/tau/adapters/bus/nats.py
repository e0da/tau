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

import asyncio
import hashlib
import json
import logging
import math
import secrets
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass
from typing import cast

import nats
from nats.aio.client import Client
from nats.aio.msg import Msg
from nats.errors import ConnectionClosedError, NoRespondersError
from nats.js.api import (
    AckPolicy,
    ConsumerConfig,
    ConsumerInfo,
    DeliverPolicy,
    DiscardPolicy,
    ExternalStream,
    KeyValueConfig,
    RetentionPolicy,
    StorageType,
    StreamConfig,
    StreamSource,
)
from nats.js.client import JetStreamContext
from nats.js.errors import (
    APIError,
    BadRequestError,
    BucketNotFoundError,
    KeyNotFoundError,
    KeyWrongLastSequenceError,
    NotFoundError,
    ServiceUnavailableError,
)
from nats.js.kv import KeyValue

from tau.contracts.bus import BusError, Envelope, Subscription
from tau.domain.bus import parse_member

HUB_STREAM = "BUS"
DEFAULT_ACK_WAIT_S = 5.0
MAX_CRASH_DELIVERIES = 5
PREFIX = "bus."
DLQ_PREFIX = "dlq."
# Bound `bus_seen` to rate * 7d keys while outliving overlapping-topic redeliveries.
SEEN_TTL_S = 7 * 24 * 3600
_LEASE_S = 2.0
_FETCH_BATCH = 256
_SEEN_ACKED = b"acked"
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_MSGS = 100_000
_MAX_ENSURE_RETRIES = 32
_HUB_LOCK_TTL_S = 5.0
_HUB_UNREACHABLE = (ServiceUnavailableError, NoRespondersError, TimeoutError)
_log = logging.getLogger(__name__)


def _parse_source_seq(header: str, local: str) -> int | None:
    """Parse leaf sequence from NATS `Nats-Stream-Source` header (`<stream>[:id] <seq> ...`)."""
    parts = header.split()
    if len(parts) < 2:  # noqa: PLR2004
        return None
    if parts[0].split(":", 1)[0] != local:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class BusSettings:
    url: str
    user: str
    password: str
    domain: str  # this machine's leaf JetStream domain
    hub_domain: str
    hub_timeout: float = 5.0
    max_bytes: int = DEFAULT_MAX_BYTES
    max_msgs: int = DEFAULT_MAX_MSGS


class NatsBus:
    """One connection to the local leaf, with JetStream contexts for the leaf and the hub."""

    def __init__(self, nc: Client, settings: BusSettings) -> None:
        self._nc = nc
        self._s = settings
        self._leaf: JetStreamContext = nc.jetstream(domain=settings.domain)
        self._hub: JetStreamContext = nc.jetstream(
            domain=settings.hub_domain, timeout=settings.hub_timeout
        )
        self._hub_ensured = False

    async def _bucket(self, name: str, *, history: int = 1, ttl: float | None = None) -> KeyValue:
        await self._ensure_hub()
        try:
            return await self._hub.key_value(name)
        except BucketNotFoundError:
            config = KeyValueConfig(bucket=name, history=history, ttl=ttl, storage=StorageType.FILE)
            return await self._hub.create_key_value(config)

    def _apply_retention(self, cfg: StreamConfig) -> bool:
        """Apply stream bounds (DiscardPolicy.NEW, no max_age); True if changed."""
        changed = (
            cfg.max_age != 0.0
            or cfg.max_bytes != self._s.max_bytes
            or cfg.max_msgs != self._s.max_msgs
            or cfg.discard != DiscardPolicy.NEW
        )
        cfg.max_age = 0.0
        cfg.max_bytes = self._s.max_bytes
        cfg.max_msgs = self._s.max_msgs
        cfg.discard = DiscardPolicy.NEW
        return changed

    async def _raw_bucket(
        self, name: str, *, history: int = 1, ttl: float | None = None
    ) -> KeyValue:
        try:
            return await self._hub.key_value(name)
        except BucketNotFoundError:
            return await self._hub.create_key_value(
                KeyValueConfig(bucket=name, history=history, ttl=ttl, storage=StorageType.FILE)
            )

    async def _register_source_cas(
        self, domain: str, *, max_retries: int = _MAX_ENSURE_RETRIES
    ) -> list[str]:
        """Record `domain` in `bus_sources` KV under CAS with jittered backoff."""
        kv = await self._raw_bucket("bus_sources")
        for attempt in range(max_retries):
            try:
                entry = await kv.get("domains")
                domains = list(json.loads((entry.value or b"[]").decode()))
                rev = entry.revision or 0
            except KeyNotFoundError:
                domains, rev = [], 0
            if domain in domains:
                return domains
            updated = sorted({*domains, domain})
            payload = json.dumps(updated).encode()
            try:
                if rev == 0:
                    await kv.create("domains", payload)
                else:
                    await kv.update("domains", payload, last=rev)
                return updated
            except KeyWrongLastSequenceError:
                jitter = 0.5 + (secrets.randbelow(1000) / 1000.0)
                await asyncio.sleep(min(0.01 * (1.5**attempt), 0.25) * jitter)
        raise BusError(f"failed to register leaf source {domain!r} after {max_retries} CAS retries")

    @asynccontextmanager
    async def _hub_sources_lock(
        self, *, max_retries: int = _MAX_ENSURE_RETRIES, ttl: float = _HUB_LOCK_TTL_S
    ) -> AsyncGenerator[Callable[[], None]]:
        """Serialize HUB_STREAM config writes across leaves via a renewable TTL KV lease."""
        lock_kv = await self._raw_bucket("bus_sources_lock", ttl=ttl)
        owner = f"{self._s.domain}:{secrets.token_hex(6)}".encode()
        rev_box = [0]
        lost = [False]
        deadline = [0.0]
        margin = ttl * 0.15
        for attempt in range(max_retries):
            try:
                rev_box[0] = int(await lock_kv.create("hub-sources-lock", owner))
                deadline[0] = time.monotonic() + ttl - margin
                break
            except KeyWrongLastSequenceError:
                jitter = 0.5 + (secrets.randbelow(1000) / 1000.0)
                await asyncio.sleep(min(0.01 * (1.5**attempt), 0.25) * jitter)
        else:
            raise BusError("failed to acquire hub-sources-lock after retries")

        async def _renew() -> None:
            while True:
                await asyncio.sleep(ttl / 3)
                try:
                    rev_box[0] = int(
                        await lock_kv.update("hub-sources-lock", owner, last=rev_box[0])
                    )
                    deadline[0] = time.monotonic() + ttl - margin
                except (KeyWrongLastSequenceError, KeyNotFoundError, BadRequestError):
                    lost[0] = True
                    return

        def check_alive() -> None:
            if lost[0] or time.monotonic() >= deadline[0]:
                raise BusError("hub-sources-lock lease lost during HUB_STREAM update")

        renew_task = asyncio.create_task(_renew())
        try:
            yield check_alive
        finally:
            renew_task.cancel()
            with suppress(Exception, asyncio.CancelledError):
                await renew_task
            with suppress(KeyNotFoundError, KeyWrongLastSequenceError, BadRequestError):
                await lock_kv.delete("hub-sources-lock", last=rev_box[0])

    async def _reconcile_hub_sources(
        self,
        kv: KeyValue,
        *,
        remove: str | None = None,
        max_retries: int = _MAX_ENSURE_RETRIES,
    ) -> None:
        """Under renewable KV lease, union `bus_sources` KV into HUB_STREAM (or remove on leave)."""
        async with self._hub_sources_lock(max_retries=max_retries) as check_alive:
            try:
                entry = await kv.get("domains")
                domains = list(json.loads((entry.value or b"[]").decode()))
            except KeyNotFoundError:
                domains = []
            sources = [
                StreamSource(name=f"{HUB_STREAM}_{d}", external=ExternalStream(api=f"$JS.{d}.API"))
                for d in domains
            ]
            try:
                info = await self._hub.stream_info(HUB_STREAM)
            except NotFoundError:
                check_alive()
                await self._hub.add_stream(
                    StreamConfig(
                        name=HUB_STREAM,
                        sources=sources,
                        retention=RetentionPolicy.INTEREST,
                        max_age=0.0,
                        max_bytes=self._s.max_bytes,
                        max_msgs=self._s.max_msgs,
                        discard=DiscardPolicy.NEW,
                    )
                )
                return
            hub = info.config
            merged = {s.name: s for s in hub.sources or []}
            before = set(merged)
            for src in sources:
                merged.setdefault(src.name, src)
            if remove is not None:
                merged.pop(f"{HUB_STREAM}_{remove}", None)
            retention_changed = self._apply_retention(hub)
            if set(merged) != before or retention_changed:
                hub.sources = list(merged.values())
                check_alive()
                await self._hub.update_stream(hub)

    async def leave_domain(self, domain: str) -> None:
        """Explicitly remove `domain` from `bus_sources` KV under CAS and from HUB_STREAM."""
        kv = await self._raw_bucket("bus_sources")
        for attempt in range(_MAX_ENSURE_RETRIES):
            try:
                entry = await kv.get("domains")
                domains = list(json.loads((entry.value or b"[]").decode()))
                rev = entry.revision or 0
            except KeyNotFoundError:
                break
            if domain not in domains:
                break
            updated = [d for d in domains if d != domain]
            try:
                await kv.update("domains", json.dumps(updated).encode(), last=rev)
                break
            except KeyWrongLastSequenceError:
                jitter = 0.5 + (secrets.randbelow(1000) / 1000.0)
                await asyncio.sleep(min(0.01 * (1.5**attempt), 0.25) * jitter)
        else:
            raise BusError(f"failed to unregister leaf source {domain!r} after CAS retries")
        await self._reconcile_hub_sources(kv, remove=domain)

    async def _ensure_hub(self) -> None:
        if self._hub_ensured:
            return
        await self._register_source_cas(self._s.domain)
        kv = await self._raw_bucket("bus_sources")
        await self._reconcile_hub_sources(kv)
        self._hub_ensured = True

    async def ensure(self) -> None:
        """Ensure this leaf's stream locally; defer hub sourcing if the hub is unreachable."""
        local = f"{HUB_STREAM}_{self._s.domain}"
        try:
            info = await self._leaf.stream_info(local)
        except NotFoundError:
            await self._leaf.add_stream(
                StreamConfig(
                    name=local,
                    subjects=[f"{PREFIX}>"],
                    max_age=0.0,
                    max_bytes=self._s.max_bytes,
                    max_msgs=self._s.max_msgs,
                    discard=DiscardPolicy.NEW,
                )
            )
        else:
            if self._apply_retention(info.config):
                await self._leaf.update_stream(info.config)
        with suppress(*_HUB_UNREACHABLE):
            await self._ensure_hub()

    @staticmethod
    def _decode_leaf_acked(raw: bytes | None) -> tuple[str, int]:
        if not raw:
            return "", 0
        try:
            data: object = json.loads(raw.decode())
            if isinstance(data, dict):
                mapping = cast("dict[str, object]", data)
                created = mapping.get("created")
                seq = mapping.get("seq")
                if isinstance(created, str) and isinstance(seq, int):
                    return created, seq
        except (ValueError, TypeError):
            pass
        return "", 0

    async def _record_confirmed_leaf_seq(self, local: str, seq: int, created: str) -> None:
        """Persist positively-observed `Nats-Stream-Source` leaf seq scoped to leaf `created`."""
        payload = json.dumps({"created": created, "seq": seq}).encode()
        try:
            kv = await self._bucket("bus_leaf_acked")
            try:
                entry = await kv.get(local)
                prev_created, prev_seq = self._decode_leaf_acked(entry.value)
                if prev_created == created and seq <= prev_seq:
                    return
                await kv.update(local, payload, last=entry.revision or 0)
            except KeyNotFoundError:
                await kv.create(local, payload)
        except (*_HUB_UNREACHABLE, KeyWrongLastSequenceError):
            return

    async def _confirmed_leaf_seq(self, local: str, created_iso: str, *, observed: int = 0) -> int:
        """Return highest leaf seq positively proven on HUB_STREAM for this leaf incarnation."""
        best = observed
        try:
            kv = await self._bucket("bus_leaf_acked")
            entry = await kv.get(local)
            prev_created, prev_seq = self._decode_leaf_acked(entry.value)
            if prev_created == created_iso:
                best = max(best, prev_seq)
        except (*_HUB_UNREACHABLE, KeyNotFoundError):
            pass
        try:
            hub_info = await self._hub.stream_info(HUB_STREAM)
            if hub_info.state.messages > 0:
                last_msg = await self._hub.get_msg(HUB_STREAM, seq=hub_info.state.last_seq)
                headers = cast("dict[str, str]", last_msg.headers or {})
                src_hdr = headers.get("Nats-Stream-Source", "")
                parsed = _parse_source_seq(src_hdr, local)
                if parsed is not None and headers.get("Tau-Leaf-Created") == created_iso:
                    best = max(best, parsed)
        except (*_HUB_UNREACHABLE, NotFoundError):
            pass
        return best

    async def _reclaim_sourced_leaf(
        self, local: str, *, observed: int = 0, force: bool = False
    ) -> bool:
        """Purge `local` up to positively-confirmed hub seq when leaf is near full (or forced)."""
        try:
            leaf_info = await self._leaf.stream_info(local)
        except (*_HUB_UNREACHABLE, NotFoundError):
            return False
        if (
            leaf_info.created is None
            or leaf_info.state.messages == 0
            or (not force and leaf_info.state.messages < max(1, self._s.max_msgs // 2))
        ):
            return False
        confirmed = await self._confirmed_leaf_seq(
            local, leaf_info.created.isoformat(), observed=observed
        )
        if confirmed >= leaf_info.state.first_seq:
            await self._leaf.purge_stream(local, seq=confirmed + 1)
            return True
        return False

    async def publish(self, env: Envelope, *, transport_id: str | None = None) -> None:
        headers = {"Nats-Msg-Id": transport_id or env.id}
        local = f"{HUB_STREAM}_{self._s.domain}"
        with suppress(*_HUB_UNREACHABLE, NotFoundError):
            leaf_info = await self._leaf.stream_info(local)
            if leaf_info.created is not None:
                headers["Tau-Leaf-Created"] = leaf_info.created.isoformat()
        try:
            await self._leaf.publish(f"{PREFIX}{env.topic}", env.encode(), headers=headers)
        except APIError as err:
            if await self._reclaim_sourced_leaf(local, force=True):
                try:
                    await self._leaf.publish(f"{PREFIX}{env.topic}", env.encode(), headers=headers)
                except APIError as retry_err:
                    raise BusError(
                        f"stream {local} rejected publish (limit reached: "
                        f"max_msgs={self._s.max_msgs}, max_bytes={self._s.max_bytes}): {retry_err}"
                    ) from retry_err
                return
            raise BusError(
                f"stream {local} rejected publish (limit reached: "
                f"max_msgs={self._s.max_msgs}, max_bytes={self._s.max_bytes}): {err}"
            ) from err

    @staticmethod
    def _consumer(member: str, topic: str) -> str:
        """One durable consumer per subscription: `<member>_<hash of its topic>`."""
        return f"{member}_{hashlib.sha256(topic.encode()).hexdigest()[:16]}"

    async def _consumers(self) -> list[ConsumerInfo]:
        await self._ensure_hub()
        return list(await self._hub.consumers_info(HUB_STREAM))

    async def subscribe(
        self, member: str, topic: str, *, ack_wait: float = DEFAULT_ACK_WAIT_S
    ) -> None:
        """Create the topic's consumer: one atomic operation, idempotent (model-0007 inv. 3)."""
        await self._ensure_hub()
        config = ConsumerConfig(
            durable_name=self._consumer(member, topic),
            filter_subject=f"{PREFIX}{topic}",
            ack_policy=AckPolicy.EXPLICIT,
            deliver_policy=DeliverPolicy.NEW,
            ack_wait=ack_wait,
        )
        await self._hub.add_consumer(HUB_STREAM, config)

    async def unsubscribe(self, member: str, topic: str) -> None:
        await self._ensure_hub()
        with suppress(NotFoundError):
            await self._hub.delete_consumer(HUB_STREAM, self._consumer(member, topic))

    async def subscriptions(self) -> tuple[Subscription, ...]:
        return tuple(
            Subscription(
                member=info.name.rsplit("_", 1)[0],
                topic=(info.config.filter_subject or "").removeprefix(PREFIX),
            )
            for info in await self._consumers()
            if info.config.durable_name
        )

    async def waiting(self, member: str) -> int:
        """Count messages ready to fetch or in-flight awaiting redelivery (B2)."""
        try:
            consumers = await self._consumers()
        except _HUB_UNREACHABLE:
            return 0
        return sum(
            (info.num_pending or 0) + (info.num_ack_pending or 0)
            for info in consumers
            if info.name.startswith(f"{member}_")
        )

    @asynccontextmanager
    async def _inbox_observer(
        self, config: ConsumerConfig
    ) -> AsyncGenerator[tuple[JetStreamContext.PullSubscription, int]]:
        observer = await self._hub.add_consumer(HUB_STREAM, config)
        try:
            subscription = await self._hub.pull_subscribe_bind(observer.name, HUB_STREAM)
            try:
                yield subscription, observer.num_pending or 0
            finally:
                with suppress(ConnectionClosedError):
                    await subscription.unsubscribe()
        finally:
            with suppress(ConnectionClosedError, NotFoundError, *_HUB_UNREACHABLE):
                await self._hub.delete_consumer(HUB_STREAM, observer.name)

    async def _inbox_consumers(self, member: str) -> tuple[ConsumerInfo, ...]:
        return tuple(
            info
            for info in await self._consumers()
            if info.config.durable_name and info.name.rsplit("_", 1)[0] == member
        )

    async def _has_unobserved_inbox(self, member: str, after: frozenset[str]) -> bool:
        return any(message_id not in after for message_id in await self.pending_inbox_ids(member))

    async def wait_for_inbox(
        self, member: str, *, timeout: float, after: frozenset[str] = frozenset()
    ) -> bool:
        """Wait for a hub arrival and leave the inbox's durable consumers untouched."""
        if not math.isfinite(timeout):
            raise BusError("inbox wake timeout must be finite")
        try:
            return await self._observe_inbox(member, timeout=timeout, after=after)
        except (ConnectionClosedError, *_HUB_UNREACHABLE) as err:
            raise BusError(f"inbox wake observer unavailable for {member}") from err

    async def _observe_inbox(self, member: str, *, timeout: float, after: frozenset[str]) -> bool:
        consumers = await self._inbox_consumers(member)
        subjects = sorted(
            {info.config.filter_subject for info in consumers if info.config.filter_subject}
        )
        if not subjects:
            raise BusError(f"{member} has no durable bus subscriptions")
        if timeout <= 0:
            return await self._has_unobserved_inbox(member, after)
        async with AsyncExitStack() as observers:
            subscriptions = [
                await observers.enter_async_context(
                    self._inbox_observer(
                        ConsumerConfig(
                            filter_subject=subject,
                            deliver_policy=DeliverPolicy.NEW,
                            ack_policy=AckPolicy.NONE,
                            inactive_threshold=timeout + self._s.hub_timeout,
                        )
                    )
                )
                for subject in subjects
            ]
            # Arm before checking the inbox so arrivals during startup cannot be lost.
            if await self._has_unobserved_inbox(member, after):
                return True
            # Use one observer per filter because a member can subscribe to overlapping topics.
            return await self._wait_for_observers(
                [subscription for subscription, _ in subscriptions], member, after, timeout
            )

    async def _wait_for_observers(
        self,
        subscriptions: list[JetStreamContext.PullSubscription],
        member: str,
        after: frozenset[str],
        timeout: float,
    ) -> bool:
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            reads = [
                asyncio.create_task(subscription.fetch(1, timeout=remaining + 1))
                for subscription in subscriptions
            ]
            try:
                completed, _ = await asyncio.wait(
                    reads, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
                )
                try:
                    arrivals = [message for read in completed for message in read.result()]
                except TimeoutError:
                    return await self._has_unobserved_inbox(member, after)
                if not arrivals:
                    return False
                if await self._has_unobserved_inbox(member, after):
                    return True
            finally:
                for read in reads:
                    read.cancel()
                await asyncio.gather(*reads, return_exceptions=True)
        return False

    async def pending_inbox_ids(self, member: str) -> tuple[str, ...]:
        """Replay only undrained receiver messages, using ephemeral read-only observers."""
        try:
            return await self._snapshot_inbox_ids(member)
        except (ConnectionClosedError, *_HUB_UNREACHABLE) as err:
            raise BusError(f"inbox identity snapshot unavailable for {member}") from err

    async def _snapshot_inbox_ids(self, member: str) -> tuple[str, ...]:
        consumers = [
            info
            for info in await self._inbox_consumers(member)
            if info.num_pending or info.num_ack_pending
        ]
        if not consumers:
            return ()
        seen = await self._bucket("bus_seen", ttl=SEEN_TTL_S)
        candidates: set[str] = set()
        for consumer in consumers:
            candidates.update(await self._read_pending_ids(consumer))
        unread: list[str] = []
        for message_id in sorted(candidates):
            try:
                acknowledged = (await seen.get(f"{member}.{message_id}")).value == _SEEN_ACKED
            except KeyNotFoundError:
                acknowledged = False
            if not acknowledged:
                unread.append(message_id)
        return tuple(unread)

    async def _read_pending_ids(self, consumer: ConsumerInfo) -> set[str]:
        floor = consumer.ack_floor.stream_seq if consumer.ack_floor is not None else 0
        config = ConsumerConfig(
            filter_subject=consumer.config.filter_subject,
            ack_policy=AckPolicy.NONE,
            inactive_threshold=self._s.hub_timeout * 2,
        )
        if floor:
            config.deliver_policy = DeliverPolicy.BY_START_SEQUENCE
            config.opt_start_seq = floor + 1
        else:
            config.deliver_policy = DeliverPolicy.BY_START_TIME
            config.opt_start_time = consumer.created
        result: set[str] = set()
        async with self._inbox_observer(config) as (subscription, remaining):
            while remaining:
                messages = await subscription.fetch(
                    min(remaining, _FETCH_BATCH), timeout=self._s.hub_timeout
                )
                result.update(self._observed_inbox_id(message) for message in messages)
                remaining -= len(messages)
        return result

    @staticmethod
    def _observed_inbox_id(message: Msg) -> str:
        try:
            return Envelope.decode(message.data).id
        except (ValueError, KeyError, TypeError):
            # Wake the real receiver so its usual drain path can dead-letter invalid input.
            return f"invalid-jetstream-{message.metadata.sequence.stream}"

    async def receiver_acks(self, member: str) -> dict[str, str]:
        """Read the retained receiver commitments from the deduplication stream."""
        prefix = f"$KV.bus_seen.{parse_member(member)}."
        stream = "KV_bus_seen"
        acknowledged_at: dict[str, str] = {}
        try:
            state = (await self._hub.stream_info(stream)).state
            cursor = state.first_seq
            while 0 < cursor <= state.last_seq:
                record = await self._hub.get_msg(
                    stream, seq=cursor, subject=f"{prefix}>", next=True
                )
                seq, subject = record.seq, record.subject
                if seq is None or seq < cursor or subject is None or not subject.startswith(prefix):
                    raise BusError(f"invalid receiver ACK stream record for {member}")
                if seq > state.last_seq:
                    break
                if record.data == _SEEN_ACKED and record.time is not None:
                    acknowledged_at[subject.removeprefix(prefix)] = record.time.isoformat()
                cursor = seq + 1
        except NotFoundError:
            pass
        except (ConnectionClosedError, *_HUB_UNREACHABLE) as err:
            raise BusError(f"receiver ACKs unavailable for {member}") from err
        return acknowledged_at

    async def ack_pending(self, member: str) -> int:
        """Count messages currently in-flight (taken but not yet acked)."""
        try:
            consumers = await self._consumers()
        except _HUB_UNREACHABLE:
            return 0
        return sum(
            info.num_ack_pending or 0 for info in consumers if info.name.startswith(f"{member}_")
        )

    async def fetch(
        self,
        member: str,
        *,
        timeout: float,
        on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
    ) -> tuple[Envelope, ...]:
        """Take pending messages across the member's consumers, oldest first (at-least-once).

        Delivery is at-least-once: `bus_seen` deduplication makes duplicates rare, but if a
        handler stalls past its lease another drainer may reclaim and run it too, so handlers
        must be idempotent. Messages whose claim is lost before commit are omitted from the
        returned tuple and logged. Undecodable payloads are dead-lettered and termed.
        Returns empty when the hub is unreachable.
        """
        try:
            seen = await self._bucket("bus_seen", ttl=SEEN_TTL_S)
            consumers = await self._consumers()
        except _HUB_UNREACHABLE:
            return ()
        pending = [
            info.name
            for info in consumers
            if info.name.startswith(f"{member}_")
            and ((info.num_pending or 0) + (info.num_ack_pending or 0)) > 0
        ]  # an empty consumer would only cost a fetch timeout
        decoded = await self._pull_and_decode(member, pending, timeout)
        claimed, duplicates, revs = await self._claim_once(seen, member, decoded)
        committed = await self._deliver_and_commit(
            seen, member, claimed, duplicates, revs, on_messages
        )
        local = f"{HUB_STREAM}_{self._s.domain}"
        with suppress(*_HUB_UNREACHABLE, NotFoundError):
            await self._record_and_reclaim_leaf(local, claimed)
        return committed

    async def _record_and_reclaim_leaf(
        self, local: str, claimed: list[tuple[Msg, Envelope]]
    ) -> None:
        if not claimed:
            return
        leaf_info = await self._leaf.stream_info(local)
        if leaf_info.created is None:
            return
        created_iso = leaf_info.created.isoformat()
        observed = max(
            (
                seq
                for msg, _ in claimed
                if (msg.headers or {}).get("Tau-Leaf-Created") == created_iso
                and (
                    seq := _parse_source_seq(
                        (msg.headers or {}).get("Nats-Stream-Source", ""), local
                    )
                )
                is not None
            ),
            default=0,
        )
        if observed > 0:
            await self._record_confirmed_leaf_seq(local, observed, created_iso)
            await self._reclaim_sourced_leaf(local, observed=observed)

    async def _pull_and_decode(
        self, member: str, consumers: list[str], timeout: float
    ) -> list[tuple[Msg, Envelope]]:
        decoded: list[tuple[Msg, Envelope]] = []
        for consumer in consumers:
            for msg in await self._read_all(consumer, timeout):
                env = await self._decode_or_deadletter(member, msg)
                if env is not None:
                    decoded.append((msg, env))
        decoded.sort(key=lambda pair: pair[1].id)
        return decoded

    async def _decode_or_deadletter(self, member: str, msg: Msg) -> Envelope | None:
        try:
            return Envelope.decode(msg.data)
        except (ValueError, KeyError, TypeError):
            # Publish outside `bus.>` so a `>` subscriber never re-ingests dead letters.
            await self._nc.publish(f"{DLQ_PREFIX}{member}", msg.data)
            await msg.term()
            return None

    async def _claim_once(
        self,
        seen: KeyValue,
        member: str,
        decoded: list[tuple[Msg, Envelope]],
    ) -> tuple[list[tuple[Msg, Envelope]], list[Msg], dict[str, int]]:
        """Claim each id with a CAS lease; dead-letter after MAX_CRASH_DELIVERIES real crashes."""
        claimed: list[tuple[Msg, Envelope]] = []
        duplicates: list[Msg] = []
        revs: dict[str, int] = {}
        for msg, env in decoded:
            status, rev = await self._take_once(seen, member, env, msg)
            if status == "claimed":
                claimed.append((msg, env))
                revs[f"{member}.{env.id}"] = rev
            elif status == "acked":
                duplicates.append(msg)
            elif status == "deadletter":
                await self._nc.publish(f"{DLQ_PREFIX}{member}", msg.data)
                await msg.term()
            else:
                delay = float(status.split(":", 1)[1]) if ":" in status else _LEASE_S / 2
                await msg.nak(delay=max(delay, 0.05))
        return claimed, duplicates, revs

    @staticmethod
    async def _rollback_claimed(
        seen: KeyValue,
        member: str,
        claimed: list[tuple[Msg, Envelope]],
        revs: dict[str, int],
        lost: set[str],
    ) -> None:
        for msg, env in claimed:
            key = f"{member}.{env.id}"
            if key in lost:
                continue
            crashes = 0
            with suppress(KeyNotFoundError):
                _, crashes = NatsBus._parse_claim((await seen.get(key)).value or b"")
            try:
                await seen.update(key, f"claimed:0.000:{crashes}".encode(), last=revs[key])
            except KeyWrongLastSequenceError:
                lost.add(key)
                continue
            await msg.nak()

    @staticmethod
    async def _heartbeat(
        seen: KeyValue,
        member: str,
        claimed: list[tuple[Msg, Envelope]],
        revs: dict[str, int],
        lost: set[str],
    ) -> None:
        while True:
            await asyncio.sleep(_LEASE_S / 4)
            for msg, env in claimed:
                key = f"{member}.{env.id}"
                if key in lost:
                    continue
                crashes = 0
                with suppress(KeyNotFoundError):
                    _, crashes = NatsBus._parse_claim((await seen.get(key)).value or b"")
                try:
                    new_rev = await seen.update(
                        key,
                        f"claimed:{time.time() + _LEASE_S:.3f}:{crashes}".encode(),
                        last=revs[key],
                    )
                except KeyWrongLastSequenceError:
                    lost.add(key)
                    continue
                revs[key] = int(new_rev)
                await msg.in_progress()
            if len(lost) == len(claimed):
                return

    async def _deliver_and_commit(
        self,
        seen: KeyValue,
        member: str,
        claimed: list[tuple[Msg, Envelope]],
        duplicates: list[Msg],
        revs: dict[str, int],
        on_messages: Callable[[tuple[Envelope, ...]], None] | None,
    ) -> tuple[Envelope, ...]:
        for msg in duplicates:
            await msg.ack()
        envelopes = tuple(env for _, env in claimed)
        lost: set[str] = set()
        if on_messages is not None and envelopes:
            hb = asyncio.create_task(self._heartbeat(seen, member, claimed, revs, lost))
            try:
                await asyncio.to_thread(on_messages, envelopes)
            except BaseException:
                hb.cancel()
                with suppress(Exception, asyncio.CancelledError):
                    await hb
                await self._rollback_claimed(seen, member, claimed, revs, lost)
                raise
            hb.cancel()
            with suppress(Exception, asyncio.CancelledError):
                await hb
        committed: list[Envelope] = []
        for msg, env in claimed:
            key = f"{member}.{env.id}"
            if key in lost:
                _log.warning("bus: claim lost during heartbeat for %s; omitting from drain", key)
                continue
            try:
                await seen.update(key, _SEEN_ACKED, last=revs[key])
            except KeyWrongLastSequenceError:
                _log.warning("bus: claim lost before commit for %s; omitting from drain", key)
                continue
            await msg.ack()
            committed.append(env)
        return tuple(committed)

    async def _read_all(self, consumer: str, timeout: float) -> list[Msg]:
        """Every message waiting on one consumer: fetch batches until a partial or empty batch."""
        sub = await self._hub.pull_subscribe_bind(consumer, HUB_STREAM)
        msgs: list[Msg] = []
        try:
            while batch := await self._batch(sub, timeout):
                msgs.extend(batch)
                if len(batch) < _FETCH_BATCH:
                    break
        finally:
            await sub.unsubscribe()
        return msgs

    @staticmethod
    async def _batch(sub: JetStreamContext.PullSubscription, timeout: float) -> list[Msg]:
        try:
            return await sub.fetch(batch=_FETCH_BATCH, timeout=timeout)
        except TimeoutError:
            return []  # the consumer is empty

    @staticmethod
    def _parse_claim(raw: bytes) -> tuple[float, int]:
        parts = raw.decode().split(":")
        if len(parts) < 3:  # noqa: PLR2004
            return (float(parts[1]) if len(parts) > 1 else 0.0), 0
        return float(parts[1]), int(parts[2])

    @staticmethod
    async def _reclaim_expired(seen: KeyValue, key: str) -> tuple[str, int]:
        try:
            entry = await seen.get(key)
        except KeyNotFoundError:
            rev = await seen.create(key, f"claimed:{time.time() + _LEASE_S:.3f}:0".encode())
            return "claimed", int(rev)
        val = entry.value or b""
        expiry, crashes = NatsBus._parse_claim(val)
        remaining = expiry - time.time()
        if val == _SEEN_ACKED or remaining > 0 or crashes + 1 >= MAX_CRASH_DELIVERIES:
            status = (
                "acked"
                if val == _SEEN_ACKED
                else (f"busy:{remaining:.3f}" if remaining > 0 else "deadletter")
            )
            return status, 0
        new_lease = f"claimed:{time.time() + _LEASE_S:.3f}:{crashes + 1}".encode()
        try:
            rev = await seen.update(key, new_lease, last=entry.revision or 0)
        except KeyWrongLastSequenceError:
            return f"busy:{_LEASE_S / 2:.3f}", 0
        return "claimed", int(rev)

    @staticmethod
    async def _take_once(seen: KeyValue, member: str, env: Envelope, msg: Msg) -> tuple[str, int]:
        """Return ('claimed', rev) or ('acked'|'deadletter'|'busy:<remaining>', 0)."""
        key = f"{member}.{env.id}"
        lease = f"claimed:{time.time() + _LEASE_S:.3f}:0".encode()
        try:
            rev = await seen.create(key, lease)
        except KeyWrongLastSequenceError:
            if msg.metadata.num_delivered <= 1:
                return "acked", 0
            return await NatsBus._reclaim_expired(seen, key)
        return "claimed", int(rev)

    async def claim_label(self, label: str, member: str) -> str | None:
        """Claim a label; return the member already holding it, if any."""
        labels = await self._bucket("bus_labels")
        for _ in range(_MAX_ENSURE_RETRIES):
            try:
                await labels.create(label, member.encode())
            except KeyWrongLastSequenceError:
                try:
                    holder = (await labels.get(label)).value or b""
                except KeyNotFoundError:
                    continue
                return None if holder.decode() == member else holder.decode()
            return None
        raise BusError(f"failed to claim label {label!r} after CAS retries")

    async def release_labels(self, member: str) -> None:
        labels = await self._bucket("bus_labels")
        # List keys via a synchronous JetStream stream_info subjects query rather than
        # `labels.keys()`, whose ephemeral ordered push watcher can see `num_pending == 0`
        # before leaf-forwarded messages arrive and spuriously raise `NoKeysError`.
        try:
            info = await self._hub.stream_info("KV_bus_labels", subjects_filter="$KV.bus_labels.>")
        except NotFoundError:
            return
        prefix = "$KV.bus_labels."
        for subject in info.state.subjects or ():
            if not subject.startswith(prefix):
                continue
            key = subject.removeprefix(prefix)
            try:
                entry = await labels.get(key)
            except KeyNotFoundError:
                continue
            if entry.value == member.encode():
                with suppress(KeyNotFoundError, KeyWrongLastSequenceError, BadRequestError):
                    await labels.delete(key, last=entry.revision)

    async def state_get(self, key: str) -> tuple[bytes | None, int]:
        state = await self._bucket("bus_state", history=16)
        try:
            entry = await state.get(key)
        except KeyNotFoundError:
            return None, 0
        return entry.value, entry.revision or 0

    async def state_put(self, key: str, value: bytes, revision: int) -> int | None:
        """CAS put: returns the new KV revision, or None when the key moved past `revision`."""
        state = await self._bucket("bus_state", history=16)
        try:
            if revision == 0:
                return int(await state.create(key, value))
            return int(await state.update(key, value, last=revision))
        except KeyWrongLastSequenceError:
            return None

    async def state_history(self, key: str) -> tuple[bytes, ...]:
        state = await self._bucket("bus_state", history=16)
        return tuple(e.value or b"" for e in await state.history(key))

    async def state_watermark_get(self) -> tuple[int, int]:
        """Return `(watermark_seq, kv_rev)` for the `bus_state` event-reconcile cursor."""
        try:
            meta = await self._bucket("bus_state_meta")
            entry = await meta.get("watermark")
        except (*_HUB_UNREACHABLE, KeyNotFoundError):
            return 0, 0
        return int((entry.value or b"0").decode()), entry.revision or 0

    async def state_watermark_advance(self, watermark: int, revision: int) -> None:
        """Advance the `bus_state` watermark monotonically under CAS."""
        try:
            meta = await self._bucket("bus_state_meta")
            payload = str(watermark).encode()
            if revision == 0:
                await meta.create("watermark", payload)
            else:
                await meta.update("watermark", payload, last=revision)
        except (*_HUB_UNREACHABLE, KeyWrongLastSequenceError):
            return

    async def state_revisions_since(self, after: int) -> tuple[tuple[str, bytes, int], ...]:
        """Read `KV_bus_state` revisions with seq > `after` via one ordered consumer."""
        try:
            info = await self._hub.stream_info("KV_bus_state")
        except (*_HUB_UNREACHABLE, NotFoundError):
            return ()
        target = info.state.last_seq
        if target <= after:
            return ()
        start = max(after + 1, info.state.first_seq)
        sub = await self._hub.subscribe(
            "$KV.bus_state.>",
            stream="KV_bus_state",
            ordered_consumer=True,
            config=ConsumerConfig(
                deliver_policy=DeliverPolicy.BY_START_SEQUENCE, opt_start_seq=start
            ),
        )
        entries: list[tuple[str, bytes, int]] = []
        try:
            while True:
                try:
                    msg = await sub.next_msg(timeout=1.0)
                except TimeoutError:
                    break
                seq = msg.metadata.sequence.stream
                op = (msg.headers or {}).get("KV-Operation", "")
                if op not in ("DEL", "PURGE"):
                    key = msg.subject.removeprefix("$KV.bus_state.")
                    entries.append((key, msg.data, seq))
                if seq >= target:
                    break
        finally:
            await sub.unsubscribe()
        return tuple(entries)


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
