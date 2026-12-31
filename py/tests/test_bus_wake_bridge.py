"""Tests for the TauBus-to-harness wake bridge runtime, inbox state filtering, and composition."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

import pytest

from tau import composition
from tau.app.bus import inbox, state, wake
from tau.contracts.bus import Bus, BusError, Envelope, Subscription
from tau.contracts.harness import (
    SessionBinding,
)
from tau.domain.bus import canonical_json
from tau.domain.bus import member_id as make_member_id
from tau.entrypoints import cli

_MEMBER = make_member_id(UUID(int=42))
_OTHER = make_member_id(UUID(int=43))


class _InMemoryBus:
    """In-memory Bus implementing InboxWakeSignal with deterministic asyncio.Event wakeups."""

    def __init__(self, *, support_wake_signal: bool = True) -> None:
        self.published: list[Envelope] = []
        self.inbox_envelopes: dict[str, list[Envelope]] = {}
        self.received_at: dict[str, dict[str, str]] = {}
        self.state: dict[str, tuple[bytes, int]] = {}
        self.state_log: list[tuple[str, bytes, int]] = []
        self.watermark: tuple[int, int] = (0, 0)
        self._rev = 0
        self._wake_events: dict[str, asyncio.Event] = {}
        self.wait_calls: list[tuple[str, float, frozenset[str]]] = []
        self.on_wait_hook: Callable[[int, frozenset[str]], None] | None = None
        if not support_wake_signal:
            self.wait_for_inbox = None  # type: ignore[assignment]
            self.pending_inbox_ids = None  # type: ignore[assignment]

    def _event(self, member: str) -> asyncio.Event:
        return self._wake_events.setdefault(member, asyncio.Event())

    def enqueue(self, member: str, msg_id: str, body: str = "ping") -> Envelope:
        env = Envelope(
            id=msg_id,
            topic=f"member.{member}",
            publisher=_OTHER,
            sent_at=datetime.now(tz=UTC),
            hops=0,
            body=body,
        )
        self.inbox_envelopes.setdefault(member, []).append(env)
        self._event(member).set()
        return env

    async def publish(self, env: Envelope) -> None:
        self.published.append(env)

    async def subscribe(self, member: str, topic: str) -> None:
        _ = (member, topic)

    async def unsubscribe(self, member: str, topic: str) -> None:
        _ = (member, topic)

    async def subscriptions(self) -> tuple[Subscription, ...]:
        return ()

    async def waiting(self, member: str) -> int:
        return len(self.inbox_envelopes.get(member, ()))

    async def fetch(
        self,
        member: str,
        *,
        timeout: float,
        on_messages: Callable[[tuple[Envelope, ...]], None] | None = None,
    ) -> tuple[Envelope, ...]:
        _ = timeout
        items = tuple(self.inbox_envelopes.pop(member, []))
        if items and on_messages is not None:
            on_messages(items)
        received = datetime.now(UTC).isoformat()
        self.received_at.setdefault(member, {}).update(
            dict.fromkeys((e.id for e in items), received)
        )
        return items

    async def receiver_acks(self, member: str) -> dict[str, str]:
        return dict(self.received_at.get(member, {}))

    async def claim_label(self, label: str, member: str) -> str | None:
        _ = (label, member)
        return None

    async def release_labels(self, member: str) -> None:
        _ = member

    async def state_get(self, key: str) -> tuple[bytes | None, int]:
        entry = self.state.get(key)
        return (None, 0) if entry is None else entry

    async def state_put(self, key: str, value: bytes, revision: int) -> int | None:
        current = self.state.get(key)
        current_rev = 0 if current is None else current[1]
        if current_rev != revision:
            return None
        self._rev += 1
        self.state[key] = (value, self._rev)
        self.state_log.append((key, value, self._rev))
        return self._rev

    async def state_revisions_since(self, after: int) -> tuple[tuple[str, bytes, int], ...]:
        return tuple(item for item in self.state_log if item[2] > after)

    async def state_watermark_get(self) -> tuple[int, int]:
        return self.watermark

    async def state_watermark_advance(self, watermark: int, revision: int) -> None:
        if self.watermark[1] == revision:
            self.watermark = (watermark, revision + 1)

    async def pending_inbox_ids(self, member: str) -> tuple[str, ...]:
        return tuple(e.id for e in self.inbox_envelopes.get(member, ()))

    async def wait_for_inbox(
        self, member: str, *, timeout: float, after: frozenset[str] = frozenset()
    ) -> bool:
        self.wait_calls.append((member, timeout, after))
        if self.on_wait_hook is not None:
            self.on_wait_hook(len(self.wait_calls), after)
        pending = await self.pending_inbox_ids(member)
        if any(msg_id not in after for msg_id in pending):
            return True
        if timeout <= 0:
            return False
        ev = self._event(member)
        ev.clear()
        try:
            await asyncio.wait_for(ev.wait(), timeout=timeout)
        except TimeoutError:
            return False
        pending_after = await self.pending_inbox_ids(member)
        return any(msg_id not in after for msg_id in pending_after)


def _binding(member: str = _MEMBER, *, generation: int = 1) -> SessionBinding:
    return SessionBinding(
        member_id=member,
        harness="codex",
        session_id="thr_1",
        owning_endpoint="/var/run/codex/thr_1.sock",
        generation=generation,
    )


def test_inbox_drain_records_receiver_evidence_without_bus_event_storm() -> None:
    async def go() -> None:
        bus = _InMemoryBus()
        await wake.link(_binding(), bus=bus)
        await bus.state_put(
            "user.status",
            canonical_json({"by": _OTHER, "value": {"ready": True}}).encode("utf-8"),
            0,
        )
        bus.enqueue(_MEMBER, "msg_1")
        drained = await inbox.drain(_MEMBER, bus=bus)
        assert [e.id for e in drained] == ["msg_1"]
        status = await wake.status(_MEMBER, bus=bus)
        ack = status["ack"]
        assert isinstance(ack, dict)
        receiver_acks = ack["receiver_acks"]
        assert isinstance(receiver_acks, dict)
        assert "msg_1" in receiver_acks
        await inbox.drain(_MEMBER, bus=bus)
        assert [env.topic for env in bus.published] == ["state.user.status"]

    asyncio.run(go())


@pytest.mark.parametrize("generation", ["1", None, True])
def test_get_rejects_malformed_binding_generation(generation: object) -> None:
    async def go() -> None:
        bus = _InMemoryBus()
        record = {**_binding().to_dict(), "generation": generation}
        await bus.state_put(f"wake.binding.{_MEMBER}", json.dumps(record).encode(), 0)
        with pytest.raises(BusError, match="corrupt session binding"):
            await wake.get(_MEMBER, bus=bus)

    asyncio.run(go())


@pytest.mark.parametrize("generation", [True, 1.5])
def test_link_rejects_invalid_generation_without_writing(generation: object) -> None:
    async def go() -> None:
        bus = _InMemoryBus()
        binding = replace(_binding(), generation=cast("int", generation))
        with pytest.raises(ValueError, match="generation must be an integer"):
            await wake.link(binding, explicit_generation=True, bus=bus)
        assert await wake.get(_MEMBER, bus=bus) is None
        assert not bus.state_log

    asyncio.run(go())


def test_explicit_binding_generation_fences_rollback_and_owner_change() -> None:
    async def go() -> None:
        bus = _InMemoryBus()
        binding = _binding(generation=3)
        await wake.link(binding, explicit_generation=True, bus=bus)
        assert await wake.link(binding, explicit_generation=True, bus=bus) == binding
        assert len(bus.state_log) == 1

        with pytest.raises(BusError, match="cannot roll back binding generation"):
            await wake.link(replace(binding, generation=2), explicit_generation=True, bus=bus)

        moved = replace(binding, owning_endpoint="/var/run/codex/new.sock")
        with pytest.raises(BusError, match="requires a newer generation"):
            await wake.link(moved, explicit_generation=True, bus=bus)

        assert await wake.get(_MEMBER, bus=bus) == binding
        advanced = await wake.link(moved, bus=bus)
        assert advanced == replace(moved, generation=4)

    asyncio.run(go())


def test_ack_state_key_rejects_wildcards() -> None:
    """Blocker 8: _ack_state_key validates member via parse_member (rejects * and >)."""

    async def go() -> None:
        bus = _InMemoryBus()
        with pytest.raises(ValueError, match="not a member id"):
            await wake.status("member_*", bus=bus)
        with pytest.raises(ValueError, match="not a member id"):
            await wake.status("member_>", bus=bus)

    asyncio.run(go())


def test_transport_receipt_survives_unavailable_wake_state_write() -> None:
    class NoWakeStateWrites(_InMemoryBus):
        async def state_put(self, key: str, value: bytes, revision: int) -> int | None:
            if key.startswith("wake.ack."):
                raise BusError("wake metadata write unavailable")
            return await super().state_put(key, value, revision)

    async def go() -> None:
        bus = NoWakeStateWrites()
        await wake.link(_binding(), bus=bus)
        envelope = bus.enqueue(_MEMBER, "msg_1")
        assert await inbox.drain(_MEMBER, bus=bus) == (envelope,)
        assert await inbox.drain(_MEMBER, bus=bus) == ()
        status = await wake.status(_MEMBER, bus=bus)
        ack = status["ack"]
        assert isinstance(ack, dict)
        assert isinstance(ack["receiver_acks"], dict)
        assert envelope.id in ack["receiver_acks"]

    asyncio.run(go())


@pytest.mark.parametrize("key", ["wake.preferences", "wake.ack.preferences"])
def test_watermark_recovery_keeps_user_key_under_wake_prefix(key: str) -> None:
    async def go() -> None:
        bus = _InMemoryBus()
        await wake.link(_binding(), bus=bus)
        await bus.state_put(
            key,
            canonical_json({"by": _OTHER, "value": {"quiet": True}}).encode("utf-8"),
            0,
        )
        assert await inbox.drain(_MEMBER, bus=bus) == ()
        assert await inbox.drain(_MEMBER, bus=bus) == ()
        assert [env.topic for env in bus.published] == [f"state.{key}"]

    asyncio.run(go())


@pytest.mark.parametrize("kind", ["ack", "binding", "ledger"])
def test_user_state_update_cannot_publish_internal_wake_key(kind: str) -> None:
    async def go() -> None:
        bus = _InMemoryBus()
        key = f"wake.{kind}.{_MEMBER}"
        with pytest.raises(BusError, match="reserved for native wake"):
            await state.update(_OTHER, key, '{"injected":true}', bus=bus)
        assert await bus.state_get(key) == (None, 0)
        assert not bus.published

    asyncio.run(go())


def _run_cli(argv: list[str]) -> int:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    return int(exc.value.code) if isinstance(exc.value.code, int) else 1


def test_cli_bus_wake_link_and_get(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bus = _InMemoryBus()

    @asynccontextmanager
    async def fake_bus() -> AsyncGenerator[Bus]:
        yield bus

    monkeypatch.setattr(composition, "bus", fake_bus)
    assert _run_cli(["bus", "wake", "get", "--member", _MEMBER]) == 1
    assert (
        _run_cli(
            [
                "bus",
                "wake",
                "link",
                "--member",
                _MEMBER,
                "--harness",
                "codex",
                "--session-id",
                "thr_1",
                "--owning-endpoint",
                "/var/run/codex/thr_1.sock",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == _binding().to_dict()
    assert _run_cli(["bus", "wake", "get", "--member", _MEMBER]) == 0
    assert json.loads(capsys.readouterr().out) == _binding().to_dict()
