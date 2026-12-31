"""The bus port (TEP-4): its Protocol, the envelope every message travels in, its errors."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, cast

ENVELOPE_VERSION = 1


class BusError(Exception):
    """A bus action that cannot be done as asked; its message names what and why."""


@dataclass(frozen=True, slots=True)
class Envelope:
    """One message as it travels: id, topic, publisher member, time, hops, body."""

    id: str
    topic: str
    publisher: str
    sent_at: datetime
    hops: int
    body: str
    revision: int | None = None

    def encode(self) -> bytes:
        payload: dict[str, object] = {
            "v": ENVELOPE_VERSION,
            "id": self.id,
            "topic": self.topic,
            "publisher": self.publisher,
            "sent_at": self.sent_at.isoformat(),
            "hops": self.hops,
            "body": self.body,
        }
        if self.revision is not None:
            payload["revision"] = self.revision
        return json.dumps(payload).encode()

    @classmethod
    def decode(cls, raw: bytes) -> Envelope:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("envelope must be a JSON object")
        data = cast("dict[str, str | int]", payload)
        if data.get("v") != ENVELOPE_VERSION:
            raise ValueError(f"unsupported envelope version: {data.get('v')!r}")
        raw_rev = data.get("revision")
        return cls(
            id=str(data["id"]),
            topic=str(data["topic"]),
            publisher=str(data["publisher"]),
            sent_at=datetime.fromisoformat(str(data["sent_at"])),
            hops=int(data["hops"]),
            body=str(data["body"]),
            revision=int(raw_rev) if raw_rev is not None else None,
        )


@dataclass(frozen=True, slots=True)
class Subscription:
    """A member's durable subscription to a topic pattern."""

    member: str
    topic: str


class InboxWakeSignal(Protocol):
    """Observe arrivals without taking ownership of durable inbox messages."""

    async def wait_for_inbox(
        self, member: str, *, timeout: float, after: frozenset[str] = frozenset()
    ) -> bool:
        """Return when unread work outside the observed IDs arrives, or False on timeout."""
        ...

    async def pending_inbox_ids(self, member: str) -> tuple[str, ...]:
        """Return the identities of pending messages without claiming or acknowledging them."""
        ...


class Bus(Protocol):
    """Topics, members' durable subscriptions, labels and tracked state, across machines."""

    async def publish(self, env: Envelope) -> None: ...

    async def subscribe(self, member: str, topic: str) -> None: ...

    async def unsubscribe(self, member: str, topic: str) -> None: ...

    async def subscriptions(self) -> tuple[Subscription, ...]:
        """Every subscription on the bus, as stored: which topics match is not the driver's call."""
        ...

    async def waiting(self, member: str) -> int:
        """Messages ready to fetch, or delivered and awaiting redelivery."""
        ...

    async def fetch(
        self,
        member: str,
        *,
        timeout: float,
        on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
    ) -> tuple[Envelope, ...]:
        """Every message waiting for the member, each taken at most once (model-0007)."""
        ...

    async def receiver_acks(self, member: str) -> dict[str, str]:
        """Map exact message IDs to retained receiver commit timestamps."""
        ...

    async def claim_label(self, label: str, member: str) -> str | None:
        """Claim a label; return the member already holding it, if any."""
        ...

    async def release_labels(self, member: str) -> None: ...

    async def state_get(self, key: str) -> tuple[bytes | None, int]:
        """The key's value and revision; `None` and 0 when unset."""
        ...

    async def state_put(self, key: str, value: bytes, revision: int) -> int | None:
        """Compare-and-set: the new revision, or None when the key moved past `revision`."""
        ...

    async def state_revisions_since(self, after: int) -> tuple[tuple[str, bytes, int], ...]:
        """Every state write past revision `after`, oldest first, as `(key, value, revision)`."""
        ...

    async def state_watermark_get(self) -> tuple[int, int]:
        """The state-event watermark and its own revision; `(0, 0)` when unset."""
        ...

    async def state_watermark_advance(self, watermark: int, revision: int) -> None:
        """Compare-and-set the watermark; a lost race leaves the winner's value."""
        ...
