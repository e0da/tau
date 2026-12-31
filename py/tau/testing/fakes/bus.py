"""An in-memory bus: what the NATS server and driver decide, simulated (TEP-4).

Each subscription is a queue of the messages published to a matching topic since it was made,
as a NATS consumer is. A member takes each message once across its subscriptions.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from tau.contracts.bus import Envelope, Subscription


def matches(pattern: str, topic: str) -> bool:
    """Whether a topic pattern matches: `*` is one token, a final `>` is one or more."""
    want, got = pattern.split("."), topic.split(".")
    for i, part in enumerate(want):
        if part == ">":
            return len(got) > i
        if i >= len(got) or part not in ("*", got[i]):
            return False
    return len(want) == len(got)


@dataclass
class FakeBus:
    pending: dict[Subscription, list[Envelope]] = field(default_factory=dict)
    taken: dict[str, set[str]] = field(default_factory=dict)  # member -> envelope ids
    labels: dict[str, str] = field(default_factory=dict)  # label -> member
    state: dict[str, tuple[bytes, int]] = field(default_factory=dict)
    revision: int = 0
    writes: list[tuple[str, bytes, int]] = field(default_factory=list)
    watermark: tuple[int, int] = (0, 0)

    received_at: dict[str, dict[str, str]] = field(default_factory=dict)

    async def publish(self, env: Envelope) -> None:
        for subscription, queue in self.pending.items():
            if matches(subscription.topic, env.topic):
                queue.append(env)

    async def subscribe(self, member: str, topic: str) -> None:
        self.pending.setdefault(Subscription(member, topic), [])

    async def unsubscribe(self, member: str, topic: str) -> None:
        self.pending.pop(Subscription(member, topic), None)

    async def subscriptions(self) -> tuple[Subscription, ...]:
        return tuple(self.pending)

    async def waiting(self, member: str) -> int:
        return sum(len(q) for s, q in self.pending.items() if s.member == member)

    async def fetch(
        self,
        member: str,
        *,
        timeout: float,
        on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
    ) -> tuple[Envelope, ...]:
        del timeout
        queues = [q for s, q in self.pending.items() if s.member == member]
        held = [list(q) for q in queues]
        taken = self.taken.setdefault(member, set())
        fresh = {env.id: env for q in queues for env in q if env.id not in taken}
        envelopes = tuple(sorted(fresh.values(), key=lambda env: env.id))
        for queue in queues:
            queue.clear()
        try:
            if on_messages is not None and envelopes:
                on_messages(envelopes)
        except BaseException:
            for queue, kept in zip(queues, held, strict=True):
                queue[:0] = kept
            raise
        received = datetime.now(UTC).isoformat()
        self.received_at.setdefault(member, {}).update(dict.fromkeys(fresh, received))
        taken.update(fresh)
        return envelopes

    async def receiver_acks(self, member: str) -> dict[str, str]:
        return dict(self.received_at.get(member, {}))

    async def claim_label(self, label: str, member: str) -> str | None:
        holder = self.labels.setdefault(label, member)
        return None if holder == member else holder

    async def release_labels(self, member: str) -> None:
        self.labels = {label: m for label, m in self.labels.items() if m != member}

    async def state_get(self, key: str) -> tuple[bytes | None, int]:
        return self.state.get(key, (None, 0))

    async def state_put(self, key: str, value: bytes, revision: int) -> int | None:
        if self.state.get(key, (b"", 0))[1] != revision:
            return None
        self.revision += 1
        self.state[key] = (value, self.revision)
        self.writes.append((key, value, self.revision))
        return self.revision

    async def state_revisions_since(self, after: int) -> tuple[tuple[str, bytes, int], ...]:
        return tuple(w for w in self.writes if w[2] > after)

    async def state_watermark_get(self) -> tuple[int, int]:
        return self.watermark

    async def state_watermark_advance(self, watermark: int, revision: int) -> None:
        if self.watermark[1] == revision:
            self.watermark = (watermark, revision + 1)
