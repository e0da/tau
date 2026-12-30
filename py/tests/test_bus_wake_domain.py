"""Pure routing and evidence reconciliation for the native wake bridge."""

from uuid import UUID

import pytest

from tau.contracts.harness import (
    NativeCallResult,
    NativeOutcome,
    SessionBinding,
    SessionProbe,
    SessionStatus,
)
from tau.domain.bus import member_id as make_member_id
from tau.domain.bus_wake import (
    UnreadSnapshot,
    WakeLedger,
    claim_in_flight,
    format_wake_message,
    has_unread,
    plan_dispatch,
    select_pending_unread,
    settle_in_flight,
    validate_binding,
)

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


_MEMBER = make_member_id(UUID(int=1))


def _binding(endpoint: str, *, session_id: str = "thr_1", generation: int = 1) -> SessionBinding:
    return SessionBinding(
        member_id=_MEMBER,
        harness="codex",
        session_id=session_id,
        owning_endpoint=endpoint,
        generation=generation,
    )


def test_domain_no_count_only_fallback() -> None:
    empty = UnreadSnapshot("worker", ())
    assert not has_unread(empty)
    assert plan_dispatch(empty, WakeLedger(), SessionProbe(SessionStatus.IDLE)).action == "noop"
    with pytest.raises(ValueError, match="real message_ids"):
        format_wake_message("worker", empty)


def test_domain_per_id_partial_progress_never_strands_fresh_message() -> None:
    """Persisted ambiguous A must NOT strand fresh B: B dispatches while A stays ambiguous."""
    ledger = WakeLedger(
        dispatched_ids=frozenset({"msg_done"}),
        unknown_ids=frozenset({"msg_A"}),
    )
    snap = UnreadSnapshot("worker", ("msg_A", "msg_B", "msg_done"))
    plan = plan_dispatch(snap, ledger, SessionProbe(SessionStatus.IDLE))
    assert plan.action == "start"
    assert plan.pending_ids == ("msg_B",)
    assert plan.ambiguous_ids == ("msg_A",)
    assert plan.deduped_ids == ("msg_done",)


def test_domain_only_ambiguous_ids_refuses_loudly() -> None:
    ledger = WakeLedger(in_flight_ids=frozenset({"msg_A"}))
    snap = UnreadSnapshot("worker", ("msg_A",))
    plan = plan_dispatch(snap, ledger, SessionProbe(SessionStatus.IDLE))
    assert plan.action == "refused"
    assert plan.ambiguous_ids == ("msg_A",)
    assert plan.pending_ids == ()
    assert plan.reason is not None and "outcome_unknown" in plan.reason


def test_domain_unknown_not_cleared_by_new_binding_generation() -> None:
    """A new binding generation alone never clears unknown_ids in WakeLedger."""
    ledger = WakeLedger(unknown_ids=frozenset({"msg_A"}))
    b2 = validate_binding(_binding("/var/run/codex/s.sock", generation=2))
    assert b2.generation == 2
    assert select_pending_unread(UnreadSnapshot("worker", ("msg_A", "msg_B")), ledger) == ("msg_B",)
    plan = plan_dispatch(
        UnreadSnapshot("worker", ("msg_A", "msg_B")),
        ledger,
        SessionProbe(SessionStatus.ACTIVE, active_turn_id="turn_9"),
    )
    assert plan.action == "steer"
    assert plan.expected_turn_id == "turn_9"
    assert plan.pending_ids == ("msg_B",)
    assert plan.ambiguous_ids == ("msg_A",)


def test_domain_validation_ledger_serde_and_probe_branches() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        validate_binding(_binding("   "))
    with pytest.raises(ValueError, match="generation"):
        validate_binding(_binding("/var/run/codex/s.sock", generation=0))

    raw = WakeLedger(
        dispatched_ids=frozenset({"d1"}),
        in_flight_ids=frozenset({"i1"}),
        unknown_ids=frozenset({"u1"}),
    ).to_dict()
    restored = WakeLedger.from_dict(raw)
    assert restored.dispatched_ids == frozenset({"d1"})
    assert WakeLedger.from_dict(None) == WakeLedger()
    with pytest.raises(ValueError, match="missing"):
        WakeLedger.from_dict({})
    with pytest.raises(ValueError, match="expected list of strings"):
        WakeLedger.from_dict({**raw, "dispatched_ids": "bad"})
    with pytest.raises(ValueError, match="all elements must be strings"):
        WakeLedger.from_dict({**raw, "dispatched_ids": [123]})

    snap = UnreadSnapshot(_MEMBER, ("m1",))
    assert "[tau-bus message_id=m1]" in format_wake_message(_MEMBER, snap)
    assert (
        plan_dispatch(
            snap, WakeLedger(dispatched_ids=frozenset({"m1"})), SessionProbe(SessionStatus.IDLE)
        ).action
        == "deduped"
    )
    assert plan_dispatch(snap, WakeLedger(), SessionProbe(SessionStatus.ACTIVE)).action == "error"
    assert (
        plan_dispatch(snap, WakeLedger(), SessionProbe(SessionStatus.NOT_LOADED)).action
        == "refused"
    )
    assert (
        plan_dispatch(snap, WakeLedger(), SessionProbe(SessionStatus.UNAVAILABLE)).action
        == "refused"
    )
    assert plan_dispatch(snap, WakeLedger(), SessionProbe(SessionStatus.ERROR)).action == "error"

    ledger, claimed = claim_in_flight(WakeLedger(dispatched_ids=frozenset({"m1"})), ("m1",))
    assert claimed == ()
    assert settle_in_flight(ledger, (), NativeCallResult(NativeOutcome.REJECTED)) == ledger
    l2, c2 = claim_in_flight(WakeLedger(), ("m2",))
    assert (
        settle_in_flight(l2, c2, NativeCallResult(NativeOutcome.REJECTED)).in_flight_ids
        == frozenset()
    )


@pytest.mark.parametrize("missing", ["dispatched_ids", "in_flight_ids", "unknown_ids"])
def test_incomplete_persisted_ledger_cannot_redispatch_unknown_id(missing: str) -> None:
    raw = WakeLedger(unknown_ids=frozenset({"msg_A"})).to_dict()
    snapshot = UnreadSnapshot(_MEMBER, ("msg_A", "msg_B"))
    plan = plan_dispatch(snapshot, WakeLedger.from_dict(raw), SessionProbe(SessionStatus.IDLE))
    assert plan.pending_ids == ("msg_B",)
    assert plan.ambiguous_ids == ("msg_A",)

    del raw[missing]
    with pytest.raises(ValueError, match=f"missing.*{missing}"):
        WakeLedger.from_dict(raw)


def test_domain_claim_and_settle_transitions() -> None:
    ledger = WakeLedger()
    ledger, claimed = claim_in_flight(ledger, ("m1", "m2", "m1"))
    assert claimed == ("m1", "m2")
    assert ledger.in_flight_ids == frozenset({"m1", "m2"})

    settled_unknown = settle_in_flight(ledger, ("m1",), NativeCallResult(NativeOutcome.UNKNOWN))
    assert settled_unknown.unknown_ids == frozenset({"m1"})
    assert settled_unknown.in_flight_ids == frozenset({"m2"})

    settled_acked = settle_in_flight(
        settled_unknown, ("m2",), NativeCallResult(NativeOutcome.ACKED, turn_id="t2")
    )
    assert settled_acked.dispatched_ids == frozenset({"m2"})
    assert settled_acked.in_flight_ids == frozenset()
    assert settled_acked.unknown_ids == frozenset({"m1"})


# --- Adapter protocol tests (real AF_UNIX sockets) ---
