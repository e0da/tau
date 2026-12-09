"""Fake-port unit tests for tau.app.bus with zero NATS or Rex IO."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest
from typeid import TypeID

from tau.app import bus
from tau.contracts.bus import BusError, BusSession
from tau.domain.bus import Envelope, subject_matches


@dataclass
class FakeTerminal:
    ident: str
    renamed: list[str] = field(default_factory=list)

    def identity(self) -> str:
        return self.ident

    def rename(self, label: str) -> None:
        self.renamed.append(label)


@dataclass
class FakeBusSession:
    labels: dict[str, str] = field(default_factory=dict)
    subs: dict[str, set[str]] = field(default_factory=dict)
    published: list[tuple[Envelope, str | None]] = field(default_factory=list)
    inbox: dict[str, list[Envelope]] = field(default_factory=dict)
    state: dict[str, tuple[bytes, int]] = field(default_factory=dict)
    state_log: list[tuple[str, bytes, int]] = field(default_factory=list)
    watermark: tuple[int, int] = (0, 0)
    fail_put_times: int = 0

    async def claim_label(self, label: str, member: str) -> str | None:
        holder = self.labels.get(label)
        if holder is not None and holder != member:
            return holder
        self.labels[label] = member
        return None

    async def release_labels(self, member: str) -> None:
        for k in [k for k, v in self.labels.items() if v == member]:
            del self.labels[k]

    async def subscribe(self, member: str, topic: str) -> None:
        self.subs.setdefault(member, set()).add(topic)

    async def unsubscribe(self, member: str, topic: str) -> None:
        self.subs.setdefault(member, set()).discard(topic)

    async def subscriptions(self, member: str) -> tuple[str, ...]:
        return tuple(sorted(self.subs.get(member, set())))

    async def subscribers(self, topic: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                m
                for m, patterns in self.subs.items()
                if any(subject_matches(p, topic) for p in patterns)
            )
        )

    async def publish(self, env: Envelope, *, transport_id: str | None = None) -> None:
        self.published.append((env, transport_id))
        for m in await self.subscribers(env.topic):
            self.inbox.setdefault(m, []).append(env)

    async def fetch(
        self,
        member: str,
        *,
        timeout: float,
        on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
    ) -> tuple[Envelope, ...]:
        del timeout
        items = tuple(self.inbox.pop(member, []))
        if on_messages is not None and items:
            on_messages(items)
        return items

    async def waiting(self, member: str) -> int:
        return len(self.inbox.get(member, []))

    async def state_get(self, key: str) -> tuple[bytes | None, int]:
        entry = self.state.get(key)
        return (None, 0) if entry is None else entry

    async def state_put(self, key: str, value: bytes, revision: int) -> int | None:
        if self.fail_put_times > 0:
            self.fail_put_times -= 1
            return None
        _, cur_rev = self.state.get(key, (b"", 0))
        if cur_rev != revision:
            return None
        new_rev = cur_rev + 1
        self.state[key] = (value, new_rev)
        self.state_log.append((key, value, len(self.state_log) + 1))
        return new_rev

    async def state_watermark_get(self) -> tuple[int, int]:
        return self.watermark

    async def state_revisions_since(self, after_seq: int) -> list[tuple[str, bytes, int]]:
        return [row for row in self.state_log if row[2] > after_seq]

    async def state_watermark_advance(self, new_seq: int, expected_rev: int) -> None:
        if self.watermark[1] == expected_rev and new_seq > self.watermark[0]:
            self.watermark = (new_seq, expected_rev + 1)


@dataclass
class FakeBusPort:
    session: FakeBusSession = field(default_factory=FakeBusSession)

    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[BusSession[Envelope]]:
        yield self.session


def test_bus_me_join_leave_and_direct_send_via_fake_ports() -> None:
    m1 = str(TypeID("member"))
    m2 = str(TypeID("member"))
    port = FakeBusPort()
    term = FakeTerminal(m1)

    assert bus.me(term) == m1
    bus.join(m1, "alice", port=port, host=term)
    assert term.renamed == ["alice"]
    assert bus.subscriptions(m1, port=port) == ("label.alice", f"member.{m1}")

    with pytest.raises(BusError, match="already held"):
        bus.join(m2, "alice", port=port, host=FakeTerminal(m2))

    with pytest.raises(BusError, match="nobody"):
        bus.send(m1, "nobody", "hi", port=port)

    sent = bus.send(m2, "alice", "hello", port=port)
    assert sent.topic == "label.alice"
    assert bus.watch(m1, port=port, timeout_s=0.1, poll_s=0.01) is True
    got = bus.drain(m1, port=port)
    assert [e.body for e in got] == ["hello"]
    assert bus.watch(m1, port=port, timeout_s=0.0, poll_s=0.01) is False

    bus.leave(m1, port=port)
    assert bus.subscriptions(m1, port=port) == ()


def test_bus_state_set_get_reconcile_and_cas_retry_via_fake_ports() -> None:
    m1 = str(TypeID("member"))
    port = FakeBusPort()

    assert bus.get("k1", port=port) is None
    assert bus.set_state(m1, "k1", '{"a":1}', port=port) is True
    assert bus.get("k1", port=port) == '{"a":1}'
    assert len(port.session.published) == 1
    env1, tid1 = port.session.published[0]
    assert env1.topic == "state.k1"
    assert env1.id == "state.k1.1"
    assert tid1 == "state.k1.1"
    # Unchanged patch returns False without writing or publishing.
    assert bus.set_state(m1, "k1", '{"a":1}', port=port) is False
    assert len(port.session.published) == 1

    # Late subscriber to state.k1 receives current value immediately.
    bus.subscribe(m1, "state.k1", port=port)
    got = bus.drain(m1, port=port)
    assert len(got) >= 1
    assert port.session.watermark[0] == 1

    # CAS retry succeeds after transient conflict; fails when retries exhausted.
    port.session.fail_put_times = 2
    assert bus.set_state(m1, "k1", '{"b":2}', port=port, max_retries=4) is True
    assert bus.get("k1", port=port) == '{"a":1,"b":2}'

    port.session.fail_put_times = 5
    with pytest.raises(BusError, match="exceeded 2 CAS retries"):
        bus.set_state(m1, "k1", '{"c":3}', port=port, max_retries=2)
