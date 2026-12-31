"""Pure TauBus-to-harness wake reconciliation and dispatch decision logic."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from tau.contracts.harness import (
    DispatchAction,
    NativeCallResult,
    NativeOutcome,
    SessionBinding,
    SessionProbe,
    SessionStatus,
)
from tau.domain.bus import parse_member


@dataclass(frozen=True, slots=True)
class UnreadSnapshot:
    """Non-destructive snapshot of unread messages waiting for a bus member."""

    member_id: str
    message_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WakeLedger:
    """Durable per-member wake idempotency state keyed strictly by real message IDs."""

    dispatched_ids: frozenset[str] = frozenset()
    in_flight_ids: frozenset[str] = frozenset()
    unknown_ids: frozenset[str] = frozenset()

    def to_dict(self) -> dict[str, object]:
        return {
            "dispatched_ids": sorted(self.dispatched_ids),
            "in_flight_ids": sorted(self.in_flight_ids),
            "unknown_ids": sorted(self.unknown_ids),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object] | None) -> WakeLedger:
        if data is None:
            return cls()
        return cls(
            dispatched_ids=_id_set(data, "dispatched_ids"),
            in_flight_ids=_id_set(data, "in_flight_ids"),
            unknown_ids=_id_set(data, "unknown_ids"),
        )


def _id_set(data: Mapping[str, object], field: str) -> frozenset[str]:
    if field not in data:
        raise ValueError(f"corrupt wake ledger: missing field {field!r}")
    raw = data[field]
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"corrupt wake ledger field {field!r}: expected list of strings")
    items = cast("list[object]", raw)
    if not all(isinstance(x, str) for x in items):
        raise ValueError(f"corrupt wake ledger field {field!r}: all elements must be strings")
    return frozenset(cast("list[str]", items))


@dataclass(frozen=True, slots=True)
class WakePlan:
    """Pure decision for a single wake cycle."""

    action: DispatchAction
    pending_ids: tuple[str, ...] = ()
    deduped_ids: tuple[str, ...] = ()
    ambiguous_ids: tuple[str, ...] = ()
    expected_turn_id: str | None = None
    reason: str | None = None


def is_internal_wake_key(key: str) -> bool:
    namespace, _, member = key.rpartition(".")
    if namespace not in ("wake.ack", "wake.binding", "wake.ledger"):
        return False
    try:
        parse_member(member)
    except ValueError:
        return False
    return True


def validate_binding(binding: SessionBinding) -> SessionBinding:
    """Validate a member's session, owning endpoint, and monotonic generation."""
    member_id = parse_member(binding.member_id)
    for field_name, value in (
        ("harness", binding.harness),
        ("session_id", binding.session_id),
        ("owning_endpoint", binding.owning_endpoint),
    ):
        if not value.strip():
            raise ValueError(f"session binding {field_name} must be non-empty")
    if type(binding.generation) is not int:
        raise ValueError("session binding generation must be an integer")
    if binding.generation < 1:
        raise ValueError(f"session binding generation must be >= 1, got {binding.generation}")
    return SessionBinding(
        member_id=member_id,
        harness=binding.harness.strip(),
        session_id=binding.session_id.strip(),
        owning_endpoint=binding.owning_endpoint.strip(),
        generation=binding.generation,
    )


def has_unread(snapshot: UnreadSnapshot) -> bool:
    return bool(snapshot.message_ids)


def select_pending_unread(snapshot: UnreadSnapshot, ledger: WakeLedger) -> tuple[str, ...]:
    """Return real unread message IDs not yet dispatched, in-flight, or unknown."""
    seen = ledger.dispatched_ids | ledger.in_flight_ids | ledger.unknown_ids
    return tuple(dict.fromkeys(msg_id for msg_id in snapshot.message_ids if msg_id not in seen))


def _plan_for_probe(
    pending: tuple[str, ...],
    deduped: tuple[str, ...],
    ambiguous: tuple[str, ...],
    probe: SessionProbe,
) -> WakePlan:
    match probe.status:
        case SessionStatus.ACTIVE if probe.active_turn_id:
            plan = WakePlan(
                "steer",
                pending_ids=pending,
                deduped_ids=deduped,
                ambiguous_ids=ambiguous,
                expected_turn_id=probe.active_turn_id,
            )
        case SessionStatus.ACTIVE:
            plan = WakePlan(
                "error",
                pending_ids=pending,
                deduped_ids=deduped,
                ambiguous_ids=ambiguous,
                reason="active session lacks turn id",
            )
        case SessionStatus.IDLE:
            plan = WakePlan(
                "start",
                pending_ids=pending,
                deduped_ids=deduped,
                ambiguous_ids=ambiguous,
            )
        case SessionStatus.NOT_LOADED:
            detail = probe.detail or "thread not loaded on owning endpoint"
            plan = WakePlan(
                "refused",
                pending_ids=pending,
                deduped_ids=deduped,
                ambiguous_ids=ambiguous,
                reason=f"not_loaded: {detail}",
            )
        case SessionStatus.UNAVAILABLE:
            detail = probe.detail or "owning endpoint unreachable"
            plan = WakePlan(
                "refused",
                pending_ids=pending,
                deduped_ids=deduped,
                ambiguous_ids=ambiguous,
                reason=f"unavailable: {detail}",
            )
        case _:
            detail = probe.detail or "probe failed"
            plan = WakePlan(
                "error",
                pending_ids=pending,
                deduped_ids=deduped,
                ambiguous_ids=ambiguous,
                reason=f"probe_error: {detail}",
            )
    return plan


def plan_dispatch(snapshot: UnreadSnapshot, ledger: WakeLedger, probe: SessionProbe) -> WakePlan:
    """Decide whether to steer, start, deduplicate, or refuse per message ID without stranding."""
    if not has_unread(snapshot):
        return WakePlan("noop")
    unique_ids = tuple(dict.fromkeys(snapshot.message_ids))
    ambiguous = tuple(
        msg_id
        for msg_id in unique_ids
        if msg_id in ledger.unknown_ids or msg_id in ledger.in_flight_ids
    )
    ambiguous_set = frozenset(ambiguous)
    deduped = tuple(
        msg_id
        for msg_id in unique_ids
        if msg_id not in ambiguous_set and msg_id in ledger.dispatched_ids
    )
    pending = select_pending_unread(snapshot, ledger)
    if pending:
        return _plan_for_probe(pending, deduped, ambiguous, probe)
    if ambiguous:
        ids = ", ".join(ambiguous)
        return WakePlan(
            "refused",
            deduped_ids=deduped,
            ambiguous_ids=ambiguous,
            reason=(
                f"outcome_unknown: prior dispatch in-flight or ambiguous for {ids} "
                f"(probe={probe.status.value})"
            ),
        )
    return WakePlan("deduped", deduped_ids=deduped)


def claim_in_flight(
    ledger: WakeLedger, pending_ids: tuple[str, ...]
) -> tuple[WakeLedger, tuple[str, ...]]:
    """Atomically claim unclaimed `pending_ids` as in-flight before native RPC."""
    taken = ledger.dispatched_ids | ledger.in_flight_ids | ledger.unknown_ids
    claimed = tuple(dict.fromkeys(i for i in pending_ids if i not in taken))
    if not claimed:
        return ledger, ()
    updated = WakeLedger(
        dispatched_ids=ledger.dispatched_ids,
        in_flight_ids=ledger.in_flight_ids | frozenset(claimed),
        unknown_ids=ledger.unknown_ids,
    )
    return updated, claimed


def settle_in_flight(
    ledger: WakeLedger,
    claimed_ids: tuple[str, ...],
    result: NativeCallResult,
) -> WakeLedger:
    """Settle previously claimed in-flight IDs after native steer/start completes."""
    ids = frozenset(claimed_ids)
    if not ids:
        return ledger
    remaining = ledger.in_flight_ids - ids
    if result.outcome is NativeOutcome.ACKED:
        return WakeLedger(
            dispatched_ids=ledger.dispatched_ids | ids,
            in_flight_ids=remaining,
            unknown_ids=ledger.unknown_ids,
        )
    if result.outcome is NativeOutcome.UNKNOWN:
        return WakeLedger(
            dispatched_ids=ledger.dispatched_ids,
            in_flight_ids=remaining,
            unknown_ids=ledger.unknown_ids | ids,
        )
    return WakeLedger(
        dispatched_ids=ledger.dispatched_ids,
        in_flight_ids=remaining,
        unknown_ids=ledger.unknown_ids,
    )


def format_wake_message(member_id: str, snapshot: UnreadSnapshot) -> str:
    """Concise wake prompt with real message_id correlation telling the receiver to drain TauBus."""
    if not snapshot.message_ids:
        raise ValueError("cannot format wake message without real message_ids")
    count = len(snapshot.message_ids)
    tags = " ".join(f"[tau-bus message_id={msg_id}]" for msg_id in snapshot.message_ids)
    return (
        f"{tags} TauBus wake: {count} unread message(s) waiting for {member_id}. "
        "Run `tau bus inbox drain` to read and acknowledge them."
    )
