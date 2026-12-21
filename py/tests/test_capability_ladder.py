"""Unit and CUE schema tests for capability driver ladders and managed browser seats (#667)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tau.domain.capability_ladder import (
    DRIVER_KIND_RANK,
    KEEP_ALIVE_KIND_RANK,
    BrowserSeatSpec,
    CapabilityDriver,
    CapabilityLadder,
    CapabilityLadderError,
    InvalidLadderError,
    KeepAliveKind,
    NoAvailableDriverError,
    RingIsolationError,
    SeatAuthRequiredError,
    SeatNotFoundError,
    SeatOwnershipError,
    SeatPoolState,
    SeatRuntimeState,
    SeatUnavailableError,
    VncEscalationDisabledError,
    VncEscalationPolicy,
    checkout_seat,
    complete_human_reauth,
    escalate_human_vnc,
    mark_auth_expired,
    release_seat,
    select_driver,
    select_keep_alive,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CAPABILITY_LADDER_SCHEMA = REPO_ROOT / "schemas" / "capability_ladder.cue"


def _make_vnc(enabled: bool = True) -> VncEscalationPolicy:
    return VncEscalationPolicy(
        enabled=enabled,
        vnc_endpoint="vncs://127.0.0.1:5901" if enabled else None,
        max_wait_seconds=900,
        pause_queued_intents=True,
        bypass_anti_bot=False,
    )


def _make_seat(
    seat_id: str = "seat_ring_a",
    ring: str = "ring_a",
    *,
    idle_ttl_seconds: int = 600,
    lease_ttl_seconds: int = 120,
    keep_alive: KeepAliveKind = "session_cookie_probe",
    vnc_enabled: bool = True,
) -> BrowserSeatSpec:
    return BrowserSeatSpec(
        seat_id=seat_id,
        ring=ring,
        principal="agent_a",
        site_domain="example.org",
        idle_ttl_seconds=idle_ttl_seconds,
        lease_ttl_seconds=lease_ttl_seconds,
        keep_alive=keep_alive,
        vnc_escalation=_make_vnc(enabled=vnc_enabled),
    )


def _make_ladder(ring: str = "ring_a") -> CapabilityLadder:
    seat = _make_seat(seat_id="seat_a", ring=ring)
    return CapabilityLadder(
        capability_id="web.action.sync",
        ring=ring,
        description="Ordered capability ladder for web.action.sync.",
        drivers=(
            CapabilityDriver(
                id="native_api_driver",
                kind="native_api",
                ring=ring,
                keep_alive="token_refresh",
                description="Direct HTTPS API driver.",
            ),
            CapabilityDriver(
                id="cli_driver",
                kind="cli",
                ring=ring,
                keep_alive="lightweight_ping",
                description="CLI fallback driver.",
            ),
            CapabilityDriver(
                id="browser_driver",
                kind="managed_browser",
                ring=ring,
                keep_alive="session_cookie_probe",
                seat_id="seat_a",
                description="Managed browser seat driver.",
            ),
            CapabilityDriver(
                id="vnc_driver",
                kind="human_vnc",
                ring=ring,
                keep_alive="human_reauth",
                seat_id="seat_a",
                description="Human-in-the-loop VNC escalation.",
            ),
        ),
        seats={"seat_a": seat},
    )


def _vet_snippet(tmp_path: Path, snippet: str) -> subprocess.CompletedProcess[str]:
    fixture = tmp_path / "fixture.cue"
    fixture.write_text(f"package schemas\n\n{snippet}\n", encoding="utf-8")
    return subprocess.run(
        ["cue", "vet", "-c", str(CAPABILITY_LADDER_SCHEMA), str(fixture)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


# ---------------------------------------------------------------------------
# 1. Domain construction & invariant validation
# ---------------------------------------------------------------------------


def test_vnc_policy_invariants() -> None:
    with pytest.raises(InvalidLadderError, match="bypass_anti_bot"):
        VncEscalationPolicy(enabled=False, bypass_anti_bot=True)
    with pytest.raises(InvalidLadderError, match="max_wait_seconds"):
        VncEscalationPolicy(enabled=False, max_wait_seconds=0)
    with pytest.raises(InvalidLadderError, match="must be an int"):
        VncEscalationPolicy(enabled=False, max_wait_seconds=True)
    with pytest.raises(InvalidLadderError, match="vnc:// or vncs://"):
        VncEscalationPolicy(enabled=True, vnc_endpoint="https://example.org/vnc")
    with pytest.raises(InvalidLadderError, match="vnc:// or vncs://"):
        VncEscalationPolicy(enabled=True, vnc_endpoint="vnc://")
    with pytest.raises(InvalidLadderError, match="vnc:// or vncs://"):
        VncEscalationPolicy(enabled=True, vnc_endpoint="vncs://")
    with pytest.raises(InvalidLadderError, match="pause queued intents"):
        VncEscalationPolicy(
            enabled=True,
            vnc_endpoint="vnc://127.0.0.1:5900",
            pause_queued_intents=False,
        )


def test_browser_seat_spec_invariants() -> None:
    with pytest.raises(InvalidLadderError, match="non-empty"):
        BrowserSeatSpec(
            seat_id="   ",
            ring="ring_a",
            principal="agent",
            site_domain="example.org",
            idle_ttl_seconds=600,
            lease_ttl_seconds=60,
            keep_alive="none",
            vnc_escalation=_make_vnc(False),
        )
    with pytest.raises(InvalidLadderError, match="isolated_profile"):
        BrowserSeatSpec(
            seat_id="s1",
            ring="ring_a",
            principal="agent",
            site_domain="example.org",
            idle_ttl_seconds=600,
            lease_ttl_seconds=60,
            keep_alive="none",
            vnc_escalation=_make_vnc(False),
            isolated_profile=False,
        )
    with pytest.raises(InvalidLadderError, match="max_concurrency"):
        BrowserSeatSpec(
            seat_id="s1",
            ring="ring_a",
            principal="agent",
            site_domain="example.org",
            idle_ttl_seconds=600,
            lease_ttl_seconds=60,
            keep_alive="none",
            vnc_escalation=_make_vnc(False),
            max_concurrency=2,
        )
    with pytest.raises(InvalidLadderError, match="must be an int"):
        BrowserSeatSpec(
            seat_id="s1",
            ring="ring_a",
            principal="agent",
            site_domain="example.org",
            idle_ttl_seconds=600,
            lease_ttl_seconds=60,
            keep_alive="none",
            vnc_escalation=_make_vnc(False),
            max_concurrency=True,
        )
    with pytest.raises(InvalidLadderError, match="must be an int"):
        BrowserSeatSpec(
            seat_id="s1",
            ring="ring_a",
            principal="agent",
            site_domain="example.org",
            idle_ttl_seconds=True,
            lease_ttl_seconds=1,
            keep_alive="none",
            vnc_escalation=_make_vnc(False),
        )
    with pytest.raises(InvalidLadderError, match="positive"):
        BrowserSeatSpec(
            seat_id="s1",
            ring="ring_a",
            principal="agent",
            site_domain="example.org",
            idle_ttl_seconds=600,
            lease_ttl_seconds=0,
            keep_alive="none",
            vnc_escalation=_make_vnc(False),
        )
    with pytest.raises(InvalidLadderError, match="exceed idle_ttl_seconds"):
        BrowserSeatSpec(
            seat_id="s1",
            ring="ring_a",
            principal="agent",
            site_domain="example.org",
            idle_ttl_seconds=100,
            lease_ttl_seconds=120,
            keep_alive="none",
            vnc_escalation=_make_vnc(False),
        )
    with pytest.raises(InvalidLadderError, match="human_reauth"):
        _make_seat(keep_alive="human_reauth", vnc_enabled=False)


def test_capability_driver_invariants() -> None:
    with pytest.raises(InvalidLadderError, match="non-empty"):
        CapabilityDriver(
            id="  ",
            kind="native_api",
            ring="ring_a",
            keep_alive="none",
            description="missing id",
        )
    with pytest.raises(InvalidLadderError, match="seat_id"):
        CapabilityDriver(
            id="browser_no_seat",
            kind="managed_browser",
            ring="ring_a",
            keep_alive="session_cookie_probe",
            description="missing seat",
        )
    with pytest.raises(InvalidLadderError, match="seat_id"):
        CapabilityDriver(
            id="browser_blank_seat",
            kind="managed_browser",
            ring="ring_a",
            keep_alive="session_cookie_probe",
            seat_id="   ",
            description="blank seat",
        )
    with pytest.raises(InvalidLadderError, match="session_cookie_probe"):
        CapabilityDriver(
            id="api_bad_ka",
            kind="native_api",
            ring="ring_a",
            keep_alive="session_cookie_probe",
            description="api cannot probe browser cookies",
        )


def test_capability_ladder_invariants() -> None:
    d_api = CapabilityDriver(
        id="api",
        kind="native_api",
        ring="ring_a",
        keep_alive="none",
        description="api",
    )
    d_cli = CapabilityDriver(
        id="cli",
        kind="cli",
        ring="ring_a",
        keep_alive="none",
        description="cli",
    )
    with pytest.raises(InvalidLadderError, match="non-empty"):
        CapabilityLadder(capability_id=" ", ring="ring_a", description="d", drivers=(d_api,))
    with pytest.raises(RingIsolationError, match="cross-ring"):
        CapabilityLadder(
            capability_id="cap.x",
            ring="ring_a",
            description="d",
            drivers=(d_api,),
            allow_cross_ring_escalation=True,
        )
    with pytest.raises(InvalidLadderError, match="at least one driver"):
        CapabilityLadder(capability_id="cap.x", ring="ring_a", description="d", drivers=())
    with pytest.raises(InvalidLadderError, match="duplicate driver id"):
        CapabilityLadder(
            capability_id="cap.x", ring="ring_a", description="d", drivers=(d_api, d_api)
        )
    with pytest.raises(InvalidLadderError, match="least-intrusive ordering"):
        CapabilityLadder(
            capability_id="cap.x", ring="ring_a", description="d", drivers=(d_cli, d_api)
        )
    with pytest.raises(RingIsolationError, match="does not match ladder ring"):
        CapabilityLadder(
            capability_id="cap.x",
            ring="ring_b",
            description="d",
            drivers=(d_api,),
        )
    seat_b = _make_seat(seat_id="seat_b", ring="ring_b")
    with pytest.raises(InvalidLadderError, match=r"does not match spec\.seat_id"):
        CapabilityLadder(
            capability_id="cap.x",
            ring="ring_b",
            description="d",
            drivers=(
                CapabilityDriver(
                    id="api_b",
                    kind="native_api",
                    ring="ring_b",
                    keep_alive="none",
                    description="api",
                ),
            ),
            seats={"wrong_key": seat_b},
        )
    with pytest.raises(RingIsolationError, match="does not match ladder ring"):
        CapabilityLadder(
            capability_id="cap.x",
            ring="ring_a",
            description="d",
            drivers=(d_api,),
            seats={"seat_b": seat_b},
        )
    with pytest.raises(SeatNotFoundError, match="undeclared seat"):
        CapabilityLadder(
            capability_id="cap.x",
            ring="ring_a",
            description="d",
            drivers=(
                CapabilityDriver(
                    id="b1",
                    kind="managed_browser",
                    ring="ring_a",
                    keep_alive="session_cookie_probe",
                    seat_id="missing_seat",
                    description="browser",
                ),
            ),
            seats={},
        )


@pytest.mark.parametrize("bad_ts", [-1, True, False, float("nan")])
def test_timestamp_validation_fails_closed(bad_ts: object) -> None:
    seat = _make_seat(seat_id="seat_a", ring="ring_a")
    ladder = _make_ladder(ring="ring_a")
    pool = SeatPoolState.from_specs([seat], now=100)

    with pytest.raises(InvalidLadderError, match="timestamp"):
        SeatPoolState.from_specs([seat], now=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        SeatRuntimeState(spec=seat, last_activity_at=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        SeatRuntimeState(spec=seat, lease_expires_at=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        select_driver(ladder, "ring_a", pool=pool, now=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        select_keep_alive(ladder.drivers[0], pool.seats["seat_a"], now=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        checkout_seat(pool, "seat_a", "ring_a", "agent-1", now=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        release_seat(pool, "seat_a", "ring_a", "agent-1", now=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        mark_auth_expired(pool, "seat_a", "ring_a", now=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        escalate_human_vnc(pool, "seat_a", "ring_a", "intent-1", now=bad_ts)  # type: ignore[arg-type]
    with pytest.raises(InvalidLadderError, match="timestamp"):
        complete_human_reauth(pool, "seat_a", "ring_a", now=bad_ts)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 2. Driver ladder selection, ordered fallback, and ring isolation
# ---------------------------------------------------------------------------


def test_select_driver_ordered_fallback_and_ring_isolation() -> None:
    ladder = _make_ladder(ring="ring_a")
    pool = SeatPoolState.from_specs([ladder.seats["seat_a"]], now=100)

    # Ring isolation: ring_b can NEVER resolve a ring_a ladder.
    with pytest.raises(RingIsolationError, match="cannot resolve ladder"):
        select_driver(ladder, "ring_b", pool=pool, now=100)

    # Tier 0: native_api selected first.
    sel0 = select_driver(ladder, "ring_a", pool=pool, now=100)
    assert sel0.driver.id == "native_api_driver"
    assert sel0.fallback_index == 0
    assert sel0.skipped_driver_ids == ()

    # Tier 1: fallback to cli when native_api unavailable.
    sel1 = select_driver(
        ladder,
        "ring_a",
        unavailable_driver_ids=("native_api_driver",),
        pool=pool,
        now=100,
    )
    assert sel1.driver.id == "cli_driver"
    assert sel1.fallback_index == 1
    assert sel1.skipped_driver_ids == ("native_api_driver",)

    # Tier 2: fallback to managed_browser when api & cli unavailable and seat is ready.
    sel2 = select_driver(
        ladder,
        "ring_a",
        unavailable_driver_ids=("native_api_driver", "cli_driver"),
        pool=pool,
        now=100,
    )
    assert sel2.driver.id == "browser_driver"
    assert sel2.seat_id == "seat_a"
    assert sel2.fallback_index == 2

    # Tier 3: when browser seat is leased, falls back to human_vnc.
    leased_pool, _ = checkout_seat(pool, "seat_a", "ring_a", "worker-1", now=100)
    sel3 = select_driver(
        ladder,
        "ring_a",
        unavailable_driver_ids=("native_api_driver", "cli_driver"),
        pool=leased_pool,
        now=110,
    )
    assert sel3.driver.id == "vnc_driver"
    assert sel3.skipped_driver_ids == ("native_api_driver", "cli_driver", "browser_driver")

    # Missing seat in pool causes managed_browser to be skipped.
    empty_pool = SeatPoolState()
    sel_empty = select_driver(
        ladder,
        "ring_a",
        unavailable_driver_ids=("native_api_driver", "cli_driver"),
        pool=empty_pool,
        now=100,
    )
    assert sel_empty.driver.id == "vnc_driver"

    # Mismatched seat ring inside pool triggers hard RingIsolationError for managed_browser
    # AND for human_vnc drivers referencing seat_id.
    tampered_pool = SeatPoolState(
        seats={"seat_a": SeatRuntimeState(spec=_make_seat(seat_id="seat_a", ring="ring_b"))}
    )
    with pytest.raises(RingIsolationError, match="belongs to ring"):
        select_driver(
            ladder,
            "ring_a",
            unavailable_driver_ids=("native_api_driver", "cli_driver"),
            pool=tampered_pool,
            now=100,
        )
    with pytest.raises(RingIsolationError, match="belongs to ring"):
        select_driver(
            ladder,
            "ring_a",
            unavailable_driver_ids=("native_api_driver", "cli_driver", "browser_driver"),
            pool=tampered_pool,
            now=100,
        )

    # All drivers unavailable raises NoAvailableDriverError.
    with pytest.raises(NoAvailableDriverError, match="no eligible driver"):
        select_driver(
            ladder,
            "ring_a",
            unavailable_driver_ids=(
                "native_api_driver",
                "cli_driver",
                "browser_driver",
                "vnc_driver",
            ),
            pool=pool,
            now=100,
        )


def test_select_driver_skips_disabled_driver() -> None:
    ladder = CapabilityLadder(
        capability_id="cap.disabled",
        ring="ring_a",
        description="Skips disabled drivers.",
        drivers=(
            CapabilityDriver(
                id="api_off",
                kind="native_api",
                ring="ring_a",
                keep_alive="none",
                description="disabled api",
                enabled=False,
            ),
            CapabilityDriver(
                id="cli_on",
                kind="cli",
                ring="ring_a",
                keep_alive="none",
                description="enabled cli",
            ),
        ),
    )
    sel = select_driver(ladder, "ring_a")
    assert sel.driver.id == "cli_on"
    assert sel.skipped_driver_ids == ("api_off",)


# ---------------------------------------------------------------------------
# 3. Managed browser seat pool: checkout, release, expiry, ring isolation, VNC
# ---------------------------------------------------------------------------


def test_seat_pool_from_specs_rejects_duplicates() -> None:
    seat = _make_seat(seat_id="dup", ring="ring_a")
    with pytest.raises(InvalidLadderError, match="duplicate browser seat_id"):
        SeatPoolState.from_specs([seat, seat])


def test_seat_checkout_ring_isolation_and_exclusive_lease() -> None:
    seat_a = _make_seat(
        seat_id="seat_a", ring="ring_a", idle_ttl_seconds=600, lease_ttl_seconds=100
    )
    pool = SeatPoolState.from_specs([seat_a], now=1000)

    # Empty/whitespace lease_owner or unknown seat rejected.
    with pytest.raises(InvalidLadderError, match="lease_owner"):
        checkout_seat(pool, "seat_a", "ring_a", "   ", now=1000)
    with pytest.raises(SeatNotFoundError, match="unknown browser seat"):
        checkout_seat(pool, "no_such_seat", "ring_a", "agent-1", now=1000)

    # Hard ring isolation: seat bound to ring_a can NEVER be checked out for ring_b.
    with pytest.raises(RingIsolationError, match="checkout denied for ring 'ring_b'"):
        checkout_seat(pool, "seat_a", "ring_b", "agent-b", now=1000)

    # Exclusive checkout succeeds for ring_a.
    pool1, leased = checkout_seat(pool, "seat_a", "ring_a", "agent-1", now=1000)
    assert leased.lease_owner == "agent-1"
    assert leased.lease_expires_at == 1100

    # Same owner can renew lease cleanly.
    pool1_renewed, renewed = checkout_seat(pool1, "seat_a", "ring_a", "agent-1", now=1050)
    assert renewed.lease_expires_at == 1150

    # Different owner is blocked while lease is active.
    with pytest.raises(SeatUnavailableError, match="exclusively leased"):
        checkout_seat(pool1_renewed, "seat_a", "ring_a", "agent-2", now=1149)

    # Releasing an expired lease is rejected so it cannot revive an idle-expired seat!
    with pytest.raises(SeatOwnershipError, match="no active lease"):
        release_seat(pool1_renewed, "seat_a", "ring_a", "agent-1", now=1150)

    # Once lease expires (now >= lease_expires_at), another owner can reclaim it.
    pool2, reclaimed = checkout_seat(pool1_renewed, "seat_a", "ring_a", "agent-2", now=1150)
    assert reclaimed.lease_owner == "agent-2"
    assert reclaimed.lease_expires_at == 1250

    # Release enforces ring isolation and matching active owner.
    with pytest.raises(RingIsolationError, match="release denied for ring 'ring_b'"):
        release_seat(pool2, "seat_a", "ring_b", "agent-2", now=1160)
    with pytest.raises(SeatOwnershipError, match="no active lease"):
        release_seat(pool2, "seat_a", "ring_a", "agent-1", now=1160)

    pool3, released = release_seat(pool2, "seat_a", "ring_a", "agent-2", now=1160)
    assert released.lease_owner is None
    assert released.lease_expires_at is None
    assert released.last_activity_at == 1160

    # Releasing an unleased seat fails.
    with pytest.raises(SeatOwnershipError, match="no active lease"):
        release_seat(pool3, "seat_a", "ring_a", "agent-2", now=1170)

    # Idle TTL expiry prevents checkout until re-authenticated.
    with pytest.raises(SeatAuthRequiredError, match="requires authentication"):
        checkout_seat(pool3, "seat_a", "ring_a", "agent-3", now=1160 + 600)

    # Idle-expired seat CAN be re-authenticated via complete_human_reauth.
    pool4, resumed = complete_human_reauth(pool3, "seat_a", "ring_a", now=1160 + 600)
    assert resumed == ()
    assert pool4.seats["seat_a"].auth_state == "authenticated"


def test_mark_auth_expired_and_vnc_escalation_lifecycle() -> None:
    seat_a = _make_seat(seat_id="seat_a", ring="ring_a", vnc_enabled=True)
    seat_no_vnc = _make_seat(seat_id="seat_no_vnc", ring="ring_a", vnc_enabled=False)
    pool = SeatPoolState.from_specs([seat_a, seat_no_vnc], now=500)

    pool1, _ = checkout_seat(pool, "seat_a", "ring_a", "agent-1", now=500)

    # Actively leased & authenticated seat cannot be forcibly re-authed.
    with pytest.raises(CapabilityLadderError, match="already authenticated"):
        complete_human_reauth(pool1, "seat_a", "ring_a", now=510)

    # Hard ring isolation on mark_auth_expired.
    with pytest.raises(RingIsolationError, match="auth expiry denied for ring 'ring_b'"):
        mark_auth_expired(pool1, "seat_a", "ring_b", now=520, reason="http_401")
    with pytest.raises(InvalidLadderError, match="reason"):
        mark_auth_expired(pool1, "seat_a", "ring_a", now=520, reason="   ")

    pool2, expired = mark_auth_expired(pool1, "seat_a", "ring_a", now=520, reason="http_401")
    assert expired.auth_state == "expired"
    assert expired.lease_owner is None
    assert expired.auth_expired_reason == "http_401"

    with pytest.raises(SeatAuthRequiredError):
        checkout_seat(pool2, "seat_a", "ring_a", "agent-1", now=525)

    # VNC escalation validation: whitespace intent, cross-ring, disabled VNC.
    with pytest.raises(InvalidLadderError, match="intent_id"):
        escalate_human_vnc(pool2, "seat_a", "ring_a", "  ", now=530)
    with pytest.raises(RingIsolationError, match="VNC escalation denied"):
        escalate_human_vnc(pool2, "seat_a", "ring_b", "intent-1", now=530)
    with pytest.raises(VncEscalationDisabledError, match="VNC escalation is disabled"):
        escalate_human_vnc(pool2, "seat_no_vnc", "ring_a", "intent-1", now=530)

    # Valid VNC escalation queues intents (deduplicated) and issues ticket.
    pool3, ticket1 = escalate_human_vnc(pool2, "seat_a", "ring_a", "intent-1", now=530)
    assert ticket1.vnc_endpoint == "vncs://127.0.0.1:5901"
    assert ticket1.queued_intents == ("intent-1",)
    assert pool3.seats["seat_a"].auth_state == "needs_auth"
    assert pool3.seats["seat_a"].vnc_escalation_active is True

    # Deduplicating same intent & adding second intent.
    pool4, ticket_dup = escalate_human_vnc(pool3, "seat_a", "ring_a", "intent-1", now=531)
    assert ticket_dup.queued_intents == ("intent-1",)
    pool5, ticket2 = escalate_human_vnc(pool4, "seat_a", "ring_a", "intent-2", now=532)
    assert ticket2.queued_intents == ("intent-1", "intent-2")

    # Cross-ring re-auth is rejected.
    with pytest.raises(RingIsolationError, match="re-auth denied"):
        complete_human_reauth(pool5, "seat_a", "ring_b", now=600)

    # Completing human re-auth restores authenticated state and drains queued intents.
    pool6, resumed = complete_human_reauth(pool5, "seat_a", "ring_a", now=600)
    assert resumed == ("intent-1", "intent-2")
    assert pool6.seats["seat_a"].auth_state == "authenticated"
    assert pool6.seats["seat_a"].lease_owner is None
    assert pool6.seats["seat_a"].lease_expires_at is None
    assert pool6.seats["seat_a"].vnc_escalation_active is False
    assert pool6.seats["seat_a"].queued_intents == ()

    # Seat can be checked out again immediately after re-auth.
    _, rechecked = checkout_seat(pool6, "seat_a", "ring_a", "agent-1", now=605)
    assert rechecked.lease_owner == "agent-1"


# ---------------------------------------------------------------------------
# 4. Keep-alive strategy selection & ranking
# ---------------------------------------------------------------------------


def test_keep_alive_selection_and_ranking() -> None:
    assert list(DRIVER_KIND_RANK.keys()) == [
        "native_api",
        "cli",
        "managed_browser",
        "human_vnc",
    ]
    assert list(KEEP_ALIVE_KIND_RANK.keys()) == [
        "none",
        "token_refresh",
        "lightweight_ping",
        "session_cookie_probe",
        "human_reauth",
    ]

    api_driver = CapabilityDriver(
        id="api",
        kind="native_api",
        ring="ring_a",
        keep_alive="token_refresh",
        description="api",
    )
    assert select_keep_alive(api_driver) == "token_refresh"

    browser_driver = CapabilityDriver(
        id="b1",
        kind="managed_browser",
        ring="ring_a",
        keep_alive="lightweight_ping",
        seat_id="seat_a",
        description="browser",
    )
    seat_a = SeatRuntimeState(
        spec=_make_seat(seat_id="seat_a", ring="ring_a", keep_alive="session_cookie_probe"),
        last_activity_at=100,
    )
    assert select_keep_alive(browser_driver, seat_a, now=200) == "lightweight_ping"

    browser_driver_probe = CapabilityDriver(
        id="b2",
        kind="managed_browser",
        ring="ring_a",
        keep_alive="session_cookie_probe",
        seat_id="seat_a",
        description="browser",
    )
    seat_token = SeatRuntimeState(
        spec=_make_seat(seat_id="seat_a", ring="ring_a", keep_alive="token_refresh"),
        last_activity_at=100,
    )
    assert select_keep_alive(browser_driver_probe, seat_token, now=200) == "token_refresh"

    assert select_keep_alive(browser_driver, seat_a, now=100 + 600) == "human_reauth"
    expired_seat = SeatRuntimeState(spec=seat_a.spec, auth_state="expired", last_activity_at=100)
    assert select_keep_alive(browser_driver, expired_seat, now=110) == "human_reauth"

    seat_b = SeatRuntimeState(
        spec=_make_seat(seat_id="seat_b", ring="ring_b"), last_activity_at=100
    )
    with pytest.raises(RingIsolationError, match="does not match seat ring"):
        select_keep_alive(browser_driver, seat_b, now=110)


# ---------------------------------------------------------------------------
# 5. CUE schema positive & negative diagnostics
# ---------------------------------------------------------------------------


def test_capability_ladder_schema_vets_cleanly_in_schemas_package() -> None:
    vet = subprocess.run(
        ["cue", "vet", "-c", "./schemas"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert vet.returncode == 0, vet.stderr

    exported = subprocess.run(
        ["cue", "export", "./schemas", "-e", "capability_ladders"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(exported.stdout)
    assert "github.pr.arm_automerge" in data["ladders"]
    assert "web.session.probe" in data["ladders"]
    assert data["ladders"]["web.session.probe"]["allow_cross_ring_escalation"] is False


@pytest.mark.parametrize(
    ("case_id", "snippet", "expected_stderr"),
    [
        (
            "cross_ring_escalation_flag_true",
            """
            bad_ladder: #CapabilityLadder & {
                capability_id: "demo.cap"
                ring: "ring_a"
                description: "invalid cross-ring flag"
                allow_cross_ring_escalation: true
                drivers: [{
                    id: "d1", kind: "native_api", ring: "ring_a",
                    keep_alive: "none", description: "api"
                }]
                seats: {}
            }
            """,
            "allow_cross_ring_escalation: conflicting values false and true",
        ),
        (
            "driver_ring_mismatch",
            """
            bad_ladder: #CapabilityLadder & {
                capability_id: "demo.cap"
                ring: "ring_a"
                description: "driver in wrong ring"
                drivers: [{
                    id: "d1", kind: "native_api", ring: "ring_b",
                    keep_alive: "none", description: "api"
                }]
                seats: {}
            }
            """,
            'conflicting values "ring_a" and "ring_b"',
        ),
        (
            "seat_ring_mismatch",
            """
            bad_ladder: #CapabilityLadder & {
                capability_id: "demo.cap"
                ring: "ring_a"
                description: "seat in wrong ring"
                drivers: [{
                    id: "d1", kind: "native_api", ring: "ring_a",
                    keep_alive: "none", description: "api"
                }]
                seats: {
                    s1: {
                        seat_id: "s1", ring: "ring_b", principal: "agent",
                        site_domain: "example.org", isolated_profile: true,
                        idle_ttl_seconds: 600, lease_ttl_seconds: 60,
                        max_concurrency: 1, keep_alive: "none",
                        vnc_escalation: { enabled: false, bypass_anti_bot: false }
                    }
                }
            }
            """,
            'conflicting values "ring_a" and "ring_b"',
        ),
        (
            "misordered_driver_ladder_browser_before_api",
            """
            bad_ladder: #CapabilityLadder & {
                capability_id: "demo.cap"
                ring: "ring_a"
                description: "wrong order"
                drivers: [
                    {
                        id: "d_browser", kind: "managed_browser", ring: "ring_a",
                        keep_alive: "session_cookie_probe", seat_id: "s1", description: "browser"
                    },
                    {
                        id: "d_api", kind: "native_api", ring: "ring_a",
                        keep_alive: "none", description: "api"
                    },
                ]
                seats: {
                    s1: {
                        seat_id: "s1", ring: "ring_a", principal: "agent",
                        site_domain: "example.org", isolated_profile: true,
                        idle_ttl_seconds: 600, lease_ttl_seconds: 60,
                        max_concurrency: 1, keep_alive: "session_cookie_probe",
                        vnc_escalation: { enabled: false, bypass_anti_bot: false }
                    }
                }
            }
            """,
            "_ordering_checks",
        ),
        (
            "managed_browser_missing_seat_id",
            """
            bad_driver: #CapabilityDriver & {
                id: "b1"
                kind: "managed_browser"
                ring: "ring_a"
                keep_alive: "session_cookie_probe"
                description: "missing seat_id"
            }
            """,
            "seat_id: field is required but not present",
        ),
        (
            "managed_browser_undeclared_seat_ref",
            """
            bad_ladder: #CapabilityLadder & {
                capability_id: "demo.cap"
                ring: "ring_a"
                description: "dangling seat ref"
                drivers: [{
                    id: "b1", kind: "managed_browser", ring: "ring_a",
                    keep_alive: "session_cookie_probe", seat_id: "ghost_seat",
                    description: "browser"
                }]
                seats: {}
            }
            """,
            "_seat_ref_checks",
        ),
        (
            "seat_not_isolated_profile",
            """
            bad_seat: #BrowserSeatSpec & {
                seat_id: "s1", ring: "ring_a", principal: "agent",
                site_domain: "example.org", isolated_profile: false,
                idle_ttl_seconds: 600, lease_ttl_seconds: 60,
                max_concurrency: 1, keep_alive: "none",
                vnc_escalation: { enabled: false, bypass_anti_bot: false }
            }
            """,
            "isolated_profile: conflicting values true and false",
        ),
        (
            "seat_max_concurrency_gt_1",
            """
            bad_seat: #BrowserSeatSpec & {
                seat_id: "s1", ring: "ring_a", principal: "agent",
                site_domain: "example.org", isolated_profile: true,
                idle_ttl_seconds: 600, lease_ttl_seconds: 60,
                max_concurrency: 2, keep_alive: "none",
                vnc_escalation: { enabled: false, bypass_anti_bot: false }
            }
            """,
            "max_concurrency: conflicting values 1 and 2",
        ),
        (
            "seat_lease_exceeds_idle_ttl",
            """
            bad_seat: #BrowserSeatSpec & {
                seat_id: "s1", ring: "ring_a", principal: "agent",
                site_domain: "example.org", isolated_profile: true,
                idle_ttl_seconds: 100, lease_ttl_seconds: 200,
                max_concurrency: 1, keep_alive: "none",
                vnc_escalation: { enabled: false, bypass_anti_bot: false }
            }
            """,
            "_lease_within_idle",
        ),
        (
            "vnc_bypass_anti_bot_true",
            """
            bad_vnc: #VncEscalationPolicy & {
                enabled: true
                vnc_endpoint: "vncs://127.0.0.1:5901"
                bypass_anti_bot: true
            }
            """,
            "bypass_anti_bot: conflicting values false and true",
        ),
        (
            "vnc_enabled_without_endpoint",
            """
            bad_vnc: #VncEscalationPolicy & {
                enabled: true
                bypass_anti_bot: false
            }
            """,
            "vnc_endpoint: field is required but not present",
        ),
        (
            "human_reauth_keep_alive_without_vnc",
            """
            bad_seat: #BrowserSeatSpec & {
                seat_id: "s1", ring: "ring_a", principal: "agent",
                site_domain: "example.org", isolated_profile: true,
                idle_ttl_seconds: 600, lease_ttl_seconds: 60,
                max_concurrency: 1, keep_alive: "human_reauth",
                vnc_escalation: { enabled: false, bypass_anti_bot: false }
            }
            """,
            "vnc_escalation.enabled: conflicting values true and false",
        ),
        (
            "duplicate_driver_ids",
            """
            bad_ladder: #CapabilityLadder & {
                capability_id: "demo.cap"
                ring: "ring_a"
                description: "duplicate ids"
                drivers: [
                    {
                        id: "dup", kind: "native_api", ring: "ring_a",
                        keep_alive: "none", description: "a"
                    },
                    {
                        id: "dup", kind: "cli", ring: "ring_a",
                        keep_alive: "none", description: "b"
                    },
                ]
                seats: {}
            }
            """,
            "_unique_driver_ids",
        ),
        (
            "whitespace_only_principal",
            """
            bad_seat: #BrowserSeatSpec & {
                seat_id: "s1", ring: "ring_a", principal: "   ",
                site_domain: "example.org", isolated_profile: true,
                idle_ttl_seconds: 600, lease_ttl_seconds: 60,
                max_concurrency: 1, keep_alive: "none",
                vnc_escalation: { enabled: false, bypass_anti_bot: false }
            }
            """,
            "principal: invalid value",
        ),
        (
            "whitespace_only_description",
            """
            bad_driver: #CapabilityDriver & {
                id: "d1", kind: "native_api", ring: "ring_a",
                keep_alive: "none", description: "   "
            }
            """,
            "description: invalid value",
        ),
    ],
)
def test_cue_vet_rejects_invalid_capability_ladder_specs(
    tmp_path: Path, case_id: str, snippet: str, expected_stderr: str
) -> None:
    result = _vet_snippet(tmp_path, snippet)
    assert result.returncode != 0, (
        f"cue vet unexpectedly accepted invalid capability ladder spec {case_id!r}"
    )
    assert expected_stderr in result.stderr, (
        f"unexpected diagnostic for {case_id!r}: expected {expected_stderr!r} in:\n{result.stderr}"
    )
