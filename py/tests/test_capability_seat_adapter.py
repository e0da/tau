"""Unit, restart-recovery, and cross-ring replay tests for capability seat JSONL adapter (#667)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from tau.adapters.capability_seat_jsonl import JsonlSeatPoolStore, apply_seat_event
from tau.contracts.capability_ladder import (
    CapabilityDriverPort,
    DriverKind,
    SeatEventKind,
    SeatPoolEvent,
    SeatPoolStore,
    SeatPoolStoreError,
)
from tau.domain.capability_ladder import (
    BrowserSeatSpec,
    RingIsolationError,
    SeatPoolState,
    VncEscalationPolicy,
    checkout_seat,
    complete_human_reauth,
    escalate_human_vnc,
    mark_auth_expired,
    release_seat,
)


@dataclass(frozen=True)
class _StubCapabilityDriver:
    driver_id: str
    kind: DriverKind
    ring: str
    available: bool = True

    def is_available(self) -> bool:
        return self.available

    def execute(self, intent: str) -> str:
        return f"{self.driver_id}:{self.ring}:{intent}"


def _make_seat_spec(
    seat_id: str = "seat-alpha-1",
    *,
    ring: str = "ring-alpha",
    vnc_enabled: bool = True,
) -> BrowserSeatSpec:
    vnc = (
        VncEscalationPolicy(
            enabled=True,
            vnc_endpoint=f"vncs://vnc.example.test:5901/{seat_id}",
            max_wait_seconds=600,
            pause_queued_intents=True,
            bypass_anti_bot=False,
        )
        if vnc_enabled
        else VncEscalationPolicy(enabled=False)
    )
    return BrowserSeatSpec(
        seat_id=seat_id,
        ring=ring,
        principal=f"bot-{ring}@example.test",
        site_domain="portal.example.test",
        idle_ttl_seconds=3600,
        lease_ttl_seconds=300,
        keep_alive="session_cookie_probe",
        vnc_escalation=vnc,
    )


def _sample_specs() -> tuple[BrowserSeatSpec, ...]:
    return (
        _make_seat_spec("seat-alpha-1", ring="ring-alpha"),
        _make_seat_spec("seat-beta-1", ring="ring-beta"),
    )


@pytest.mark.contract
def test_capability_driver_port_and_seat_pool_store_protocols(tmp_path: Path) -> None:
    driver: CapabilityDriverPort[str, str] = _StubCapabilityDriver(
        driver_id="api-primary",
        kind="native_api",
        ring="ring-alpha",
    )
    assert driver.driver_id == "api-primary"
    assert driver.kind == "native_api"
    assert driver.ring == "ring-alpha"
    assert driver.is_available() is True
    assert driver.execute("fetch-ticket") == "api-primary:ring-alpha:fetch-ticket"

    store: SeatPoolStore[SeatPoolState] = JsonlSeatPoolStore(tmp_path / "seats.jsonl")
    assert store.load_state() is None
    assert store.load_events() == ()


@pytest.mark.contract
def test_seat_pool_store_error_validates_one_based_line_number() -> None:
    err_no_line = SeatPoolStoreError("disk full")
    assert err_no_line.line_number is None
    assert "disk full" in str(err_no_line)

    err_line = SeatPoolStoreError("malformed JSON", line_number=3)
    assert err_line.line_number == 3
    assert "line 3: malformed JSON" in str(err_line)

    for bad_line in (0, -1, True, False):
        with pytest.raises(ValueError, match="1-based positive int"):
            SeatPoolStoreError("bad", line_number=cast(int, bad_line))


@pytest.mark.conformance
def test_jsonl_store_full_lifecycle_restart_recovery_and_fsync(tmp_path: Path) -> None:
    specs = _sample_specs()
    store_path = tmp_path / "nested" / "seat_pool.jsonl"
    fsync_fds: list[int] = []
    store = JsonlSeatPoolStore(store_path, fsync=fsync_fds.append)

    initial_pool = SeatPoolState.from_specs(specs, now=100)
    store.save_state(initial_pool)

    events = (
        SeatPoolEvent("checkout", "seat-alpha-1", "ring-alpha", 110, lease_owner="agent-1"),
        SeatPoolEvent("release", "seat-alpha-1", "ring-alpha", 150, lease_owner="agent-1"),
        SeatPoolEvent(
            "auth_expired",
            "seat-alpha-1",
            "ring-alpha",
            200,
            reason="cookie_rotated",
        ),
        SeatPoolEvent("vnc_escalate", "seat-alpha-1", "ring-alpha", 210, intent_id="intent-1"),
        SeatPoolEvent("vnc_escalate", "seat-alpha-1", "ring-alpha", 220, intent_id="intent-2"),
        SeatPoolEvent("human_reauth", "seat-alpha-1", "ring-alpha", 300),
        SeatPoolEvent("checkout", "seat-alpha-1", "ring-alpha", 310, lease_owner="agent-2"),
    )
    for event in events:
        store.append_event(event)

    # 1 snapshot + 7 events => 8 durable fsync calls.
    assert len(fsync_fds) == 8
    assert all(isinstance(fd, int) and fd >= 0 for fd in fsync_fds)

    # Simulate process restart with a fresh adapter instance.
    restarted = JsonlSeatPoolStore(store_path)
    assert restarted.load_events() == events

    recovered_from_snapshot = restarted.load_state()
    recovered_from_replay = restarted.replay(specs, now=100)

    # Compute exact reference state via pure domain transitions.
    expected = initial_pool
    expected, _ = checkout_seat(expected, "seat-alpha-1", "ring-alpha", "agent-1", 110)
    expected, _ = release_seat(expected, "seat-alpha-1", "ring-alpha", "agent-1", 150)
    expected, _ = mark_auth_expired(
        expected, "seat-alpha-1", "ring-alpha", 200, reason="cookie_rotated"
    )
    expected, _ = escalate_human_vnc(expected, "seat-alpha-1", "ring-alpha", "intent-1", 210)
    expected, _ = escalate_human_vnc(expected, "seat-alpha-1", "ring-alpha", "intent-2", 220)
    expected, _ = complete_human_reauth(expected, "seat-alpha-1", "ring-alpha", 300)
    expected, _ = checkout_seat(expected, "seat-alpha-1", "ring-alpha", "agent-2", 310)

    assert recovered_from_snapshot == expected
    assert recovered_from_replay == expected
    assert recovered_from_snapshot is not None
    seat = recovered_from_snapshot.seats["seat-alpha-1"]
    assert seat.auth_state == "authenticated"
    assert seat.lease_owner == "agent-2"
    assert seat.lease_expires_at == 610
    assert seat.vnc_escalation_active is False
    assert seat.queued_intents == ()
    assert seat.auth_expired_reason is None


@pytest.mark.conformance
def test_jsonl_store_latest_snapshot_supersedes_earlier_snapshots(tmp_path: Path) -> None:
    specs = _sample_specs()
    store_path = tmp_path / "snapshots.jsonl"
    store = JsonlSeatPoolStore(store_path)

    pool0 = SeatPoolState.from_specs(specs, now=0)
    store.save_state(pool0)
    store.append_event(
        SeatPoolEvent("checkout", "seat-alpha-1", "ring-alpha", 10, lease_owner="agent-old")
    )

    pool_mid, _ = mark_auth_expired(pool0, "seat-alpha-1", "ring-alpha", 50, reason="manual_reset")
    store.save_state(pool_mid)
    store.append_event(
        SeatPoolEvent("vnc_escalate", "seat-alpha-1", "ring-alpha", 60, intent_id="intent-after")
    )

    reloaded = JsonlSeatPoolStore(store_path).load_state()
    assert reloaded is not None
    seat = reloaded.seats["seat-alpha-1"]
    assert seat.auth_state == "needs_auth"
    assert seat.vnc_escalation_active is True
    assert seat.queued_intents == ("intent-after",)
    assert seat.auth_expired_reason == "manual_reset"
    assert len(JsonlSeatPoolStore(store_path).load_events()) == 2


@pytest.mark.conformance
def test_jsonl_store_load_state_without_snapshot_fails_closed(tmp_path: Path) -> None:
    specs = _sample_specs()
    store = JsonlSeatPoolStore(tmp_path / "events_only.jsonl")
    store.append_event(
        SeatPoolEvent("checkout", "seat-alpha-1", "ring-alpha", 10, lease_owner="agent-1")
    )

    with pytest.raises(SeatPoolStoreError, match="without a snapshot"):
        store.load_state()

    replayed = store.replay(specs, now=0)
    assert replayed.seats["seat-alpha-1"].lease_owner == "agent-1"


@pytest.mark.conformance
@pytest.mark.parametrize(
    "cross_ring_event",
    [
        SeatPoolEvent("checkout", "seat-alpha-1", "ring-beta", 10, lease_owner="agent-1"),
        SeatPoolEvent("release", "seat-alpha-1", "ring-beta", 10, lease_owner="agent-1"),
        SeatPoolEvent("auth_expired", "seat-alpha-1", "ring-beta", 10, reason="expired"),
        SeatPoolEvent("vnc_escalate", "seat-alpha-1", "ring-beta", 10, intent_id="intent-1"),
        SeatPoolEvent("human_reauth", "seat-alpha-1", "ring-beta", 10),
    ],
)
def test_cross_ring_replay_preserves_hard_ring_isolation_error(
    tmp_path: Path,
    cross_ring_event: SeatPoolEvent,
) -> None:
    specs = _sample_specs()
    store = JsonlSeatPoolStore(tmp_path / f"cross_{cross_ring_event.kind}.jsonl")
    store.save_state(SeatPoolState.from_specs(specs, now=0))
    store.append_event(cross_ring_event)

    with pytest.raises(RingIsolationError, match="bound to ring 'ring-alpha'"):
        store.load_state()

    with pytest.raises(RingIsolationError, match="bound to ring 'ring-alpha'"):
        store.replay(specs, now=0)


@pytest.mark.unit
def test_apply_seat_event_rejects_cross_ring_directly() -> None:
    pool = SeatPoolState.from_specs(_sample_specs(), now=0)
    with pytest.raises(RingIsolationError):
        apply_seat_event(
            pool,
            SeatPoolEvent("checkout", "seat-alpha-1", "ring-beta", 5, lease_owner="agent-x"),
        )


@pytest.mark.conformance
def test_strict_non_bool_int_timestamps_and_event_validation(tmp_path: Path) -> None:
    specs = _sample_specs()
    store_path = tmp_path / "strict.jsonl"
    store = JsonlSeatPoolStore(store_path)

    for bad_now in (-1, True, False, 1.5, "10"):
        with pytest.raises(SeatPoolStoreError, match="field 'now' must be a non-negative integer"):
            store.append_event(
                SeatPoolEvent(
                    "checkout",
                    "seat-alpha-1",
                    "ring-alpha",
                    cast(int, bad_now),
                    lease_owner="agent-1",
                )
            )
        with pytest.raises(SeatPoolStoreError, match="field 'now' must be a non-negative integer"):
            store.replay(specs, now=cast(int, bad_now))

    with pytest.raises(SeatPoolStoreError, match="unknown seat event kind"):
        store.append_event(
            SeatPoolEvent(
                cast(SeatEventKind, "bogus"),
                "seat-alpha-1",
                "ring-alpha",
                10,
            )
        )
    with pytest.raises(SeatPoolStoreError, match="checkout event requires a non-empty"):
        store.append_event(SeatPoolEvent("checkout", "seat-alpha-1", "ring-alpha", 10))
    with pytest.raises(SeatPoolStoreError, match="release event requires a non-empty"):
        store.append_event(
            SeatPoolEvent("release", "seat-alpha-1", "ring-alpha", 10, lease_owner=" ")
        )
    with pytest.raises(SeatPoolStoreError, match="vnc_escalate event requires a non-empty"):
        store.append_event(SeatPoolEvent("vnc_escalate", "seat-alpha-1", "ring-alpha", 10))
    with pytest.raises(SeatPoolStoreError, match="auth_expired event 'reason'"):
        store.append_event(
            SeatPoolEvent("auth_expired", "seat-alpha-1", "ring-alpha", 10, reason="  ")
        )
    assert not store_path.exists()


@pytest.mark.conformance
def test_directory_target_guard_prevents_lock_file_creation(tmp_path: Path) -> None:
    target_dir = tmp_path / "dir_target"
    target_dir.mkdir()
    store = JsonlSeatPoolStore(target_dir)
    pool = SeatPoolState.from_specs(_sample_specs(), now=0)
    event = SeatPoolEvent("checkout", "seat-alpha-1", "ring-alpha", 10, lease_owner="agent-1")

    with pytest.raises(SeatPoolStoreError, match="not a file"):
        store.save_state(pool)
    with pytest.raises(SeatPoolStoreError, match="not a file"):
        store.append_event(event)
    with pytest.raises(SeatPoolStoreError, match="not a file"):
        store.load_state()
    with pytest.raises(SeatPoolStoreError, match="not a file"):
        store.load_events()
    with pytest.raises(SeatPoolStoreError, match="not a file"):
        store.replay(_sample_specs(), now=0)

    # Guard must run BEFORE acquiring the sidecar .lock file.
    assert not (tmp_path / "dir_target.lock").exists()


@pytest.mark.conformance
def test_fail_closed_on_truncated_line_with_line_number(tmp_path: Path) -> None:
    store_path = tmp_path / "truncated.jsonl"
    store = JsonlSeatPoolStore(store_path)
    store.save_state(SeatPoolState.from_specs(_sample_specs(), now=0))
    with store_path.open("ab") as fh:
        fh.write(b'{"kind":"checkout","now":10,"record_type":"event"')

    with pytest.raises(SeatPoolStoreError, match="line 2: truncated line") as exc_info:
        store.load_events()
    assert exc_info.value.line_number == 2

    with pytest.raises(SeatPoolStoreError, match="line 2: truncated line") as exc_info2:
        store.load_state()
    assert exc_info2.value.line_number == 2


@pytest.mark.conformance
@pytest.mark.parametrize(
    ("bad_bytes", "expected_fragment"),
    [
        (b"{not-json\n", "malformed JSON"),
        (b"\xff\xfe\n", "invalid UTF-8"),
        (b"\n", "empty store line"),
        (b"[1,2,3]\n", "must be a JSON object"),
        (b'{"record_type":"mystery"}\n', "unknown record_type"),
        (
            b'{"kind":"bogus","now":10,"record_type":"event","ring":"ring-alpha","seat_id":"s1"}\n',
            "unknown seat event kind 'bogus'",
        ),
        (
            b'{"kind":"checkout","lease_owner":"a","now":true,"record_type":"event",'
            b'"ring":"ring-alpha","seat_id":"s1"}\n',
            "field 'now' must be a non-negative integer",
        ),
        (
            b'{"kind":"checkout","lease_owner":"a","now":-5,"record_type":"event",'
            b'"ring":"ring-alpha","seat_id":"s1"}\n',
            "field 'now' must be a non-negative integer",
        ),
        (
            b'{"kind":"checkout","lease_owner":null,"now":5,"record_type":"event",'
            b'"ring":"ring-alpha","seat_id":"s1"}\n',
            "checkout event requires a non-empty 'lease_owner'",
        ),
        (
            b'{"kind":"vnc_escalate","intent_id":null,"now":5,"record_type":"event",'
            b'"ring":"ring-alpha","seat_id":"s1"}\n',
            "vnc_escalate event requires a non-empty 'intent_id'",
        ),
    ],
)
def test_fail_closed_on_corrupted_jsonl_lines_with_line_numbers(
    tmp_path: Path,
    bad_bytes: bytes,
    expected_fragment: str,
) -> None:
    store_path = tmp_path / "corrupt.jsonl"
    store = JsonlSeatPoolStore(store_path)
    store.save_state(SeatPoolState.from_specs(_sample_specs(), now=0))
    with store_path.open("ab") as fh:
        fh.write(bad_bytes)

    with pytest.raises(SeatPoolStoreError, match=f"line 2: .*{expected_fragment}") as exc_info:
        store.load_events()
    assert exc_info.value.line_number == 2

    with pytest.raises(SeatPoolStoreError, match=f"line 2: .*{expected_fragment}") as exc_info2:
        store.load_state()
    assert exc_info2.value.line_number == 2


@pytest.mark.conformance
def test_fail_closed_on_tampered_snapshot_invariants_with_line_number(tmp_path: Path) -> None:
    store_path = tmp_path / "tampered_snapshot.jsonl"
    store = JsonlSeatPoolStore(store_path)
    store.save_state(SeatPoolState.from_specs(_sample_specs(), now=0))

    # Corrupt line 1 by flipping bypass_anti_bot to true.
    raw = store_path.read_text(encoding="utf-8")
    tampered = raw.replace('"bypass_anti_bot":false', '"bypass_anti_bot":true', 1)
    store_path.write_text(tampered, encoding="utf-8")

    with pytest.raises(SeatPoolStoreError, match=r"line 1: .*bypass_anti_bot") as exc_info:
        store.load_state()
    assert exc_info.value.line_number == 1

    # Also test bool timestamp in snapshot line 1.
    bool_ts = raw.replace('"last_activity_at":0', '"last_activity_at":true', 1)
    store_path.write_text(bool_ts, encoding="utf-8")

    with pytest.raises(
        SeatPoolStoreError,
        match=r"line 1: .*'last_activity_at' must be a non-negative integer",
    ) as exc_info2:
        store.load_state()
    assert exc_info2.value.line_number == 1
