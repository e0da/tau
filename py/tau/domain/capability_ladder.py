"""Pure domain model for intent-based capability driver ladders & managed browser seats (#667)."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

DriverKind = Literal["native_api", "cli", "managed_browser", "human_vnc"]
KeepAliveKind = Literal[
    "none",
    "token_refresh",
    "lightweight_ping",
    "session_cookie_probe",
    "human_reauth",
]
SeatAuthState = Literal["authenticated", "needs_auth", "expired"]

DRIVER_KIND_RANK: dict[DriverKind, int] = {
    "native_api": 0,
    "cli": 1,
    "managed_browser": 2,
    "human_vnc": 3,
}

KEEP_ALIVE_KIND_RANK: dict[KeepAliveKind, int] = {
    "none": 0,
    "token_refresh": 1,
    "lightweight_ping": 2,
    "session_cookie_probe": 3,
    "human_reauth": 4,
}

_VNC_ENDPOINT_RE = re.compile(r"^vncs?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9._/?=&%-]*)?$")


class CapabilityLadderError(ValueError):
    """Base error for capability driver ladder and browser seat invariants."""


class InvalidLadderError(CapabilityLadderError):
    """Raised when a capability ladder, driver, or browser seat spec is invalid."""


class RingIsolationError(CapabilityLadderError):
    """Raised on any attempt to cross trust-ring boundaries for drivers or browser seats."""


class NoAvailableDriverError(CapabilityLadderError):
    """Raised when no eligible driver remains on the capability ladder."""


class SeatNotFoundError(CapabilityLadderError):
    """Raised when referencing an undeclared browser seat."""


class SeatUnavailableError(CapabilityLadderError):
    """Raised when a browser seat is exclusively leased by another owner."""


class SeatAuthRequiredError(CapabilityLadderError):
    """Raised when a browser seat requires authentication before checkout."""


class SeatOwnershipError(CapabilityLadderError):
    """Raised when a caller attempts to release a seat it does not actively own."""


class VncEscalationDisabledError(CapabilityLadderError):
    """Raised when human VNC escalation is requested on a seat with VNC disabled."""


def _require_non_blank(value: str, label: str) -> None:
    if not value or not value.strip():
        raise InvalidLadderError(f"{label} must be non-empty and non-whitespace")


def _require_strict_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidLadderError(f"{label} must be an int, got {type(value).__name__}")
    return value


def _validate_timestamp(now: object) -> int:
    if isinstance(now, bool) or not isinstance(now, int) or now < 0:
        raise InvalidLadderError(f"timestamp must be a non-negative int, got {now!r}")
    return now


@dataclass(frozen=True)
class VncEscalationPolicy:
    """Human-in-the-loop VNC escalation policy for login/2FA/CAPTCHA."""

    enabled: bool
    vnc_endpoint: str | None = None
    max_wait_seconds: int = 900
    pause_queued_intents: bool = True
    bypass_anti_bot: bool = False

    def __post_init__(self) -> None:
        if self.bypass_anti_bot:
            raise InvalidLadderError("bypass_anti_bot must always be False")
        max_wait = _require_strict_int(self.max_wait_seconds, "max_wait_seconds")
        if max_wait <= 0:
            raise InvalidLadderError("max_wait_seconds must be positive")
        if self.enabled:
            if not self.vnc_endpoint or not _VNC_ENDPOINT_RE.match(self.vnc_endpoint):
                raise InvalidLadderError(
                    "enabled VNC escalation requires a valid vnc:// or vncs:// endpoint with host"
                )
            if not self.pause_queued_intents:
                raise InvalidLadderError("enabled VNC escalation must pause queued intents")


@dataclass(frozen=True)
class BrowserSeatSpec:
    """Single-ring, profile-isolated managed browser seat specification."""

    seat_id: str
    ring: str
    principal: str
    site_domain: str
    idle_ttl_seconds: int
    lease_ttl_seconds: int
    keep_alive: KeepAliveKind
    vnc_escalation: VncEscalationPolicy
    isolated_profile: bool = True
    max_concurrency: int = 1

    def __post_init__(self) -> None:
        _require_non_blank(self.seat_id, "seat_id")
        _require_non_blank(self.ring, "ring")
        _require_non_blank(self.principal, "principal")
        _require_non_blank(self.site_domain, "site_domain")
        if not self.isolated_profile:
            raise InvalidLadderError("browser seats must use isolated_profile=True")
        max_conc = _require_strict_int(self.max_concurrency, "max_concurrency")
        if max_conc != 1:
            raise InvalidLadderError("browser seats enforce exclusive leasing (max_concurrency=1)")
        idle_ttl = _require_strict_int(self.idle_ttl_seconds, "idle_ttl_seconds")
        lease_ttl = _require_strict_int(self.lease_ttl_seconds, "lease_ttl_seconds")
        if lease_ttl <= 0 or idle_ttl <= 0:
            raise InvalidLadderError("lease_ttl_seconds and idle_ttl_seconds must be positive")
        if lease_ttl > idle_ttl:
            raise InvalidLadderError("lease_ttl_seconds cannot exceed idle_ttl_seconds")
        if self.keep_alive == "human_reauth" and not self.vnc_escalation.enabled:
            raise InvalidLadderError(
                "keep_alive='human_reauth' requires vnc_escalation.enabled=True"
            )


@dataclass(frozen=True)
class CapabilityDriver:
    """Single execution driver tier on a capability ladder."""

    id: str
    kind: DriverKind
    ring: str
    keep_alive: KeepAliveKind
    description: str
    seat_id: str | None = None
    enabled: bool = True

    def __post_init__(self) -> None:
        _require_non_blank(self.id, "driver id")
        _require_non_blank(self.ring, "driver ring")
        _require_non_blank(self.description, "driver description")
        if self.kind == "managed_browser" and (not self.seat_id or not self.seat_id.strip()):
            raise InvalidLadderError("managed_browser drivers require a non-blank seat_id")
        if self.kind in ("native_api", "cli") and self.keep_alive == "session_cookie_probe":
            raise InvalidLadderError(
                f"{self.kind} drivers cannot use session_cookie_probe keep-alive"
            )


@dataclass(frozen=True)
class CapabilityLadder:
    """Ordered least-intrusive driver ladder bound to a single trust ring."""

    capability_id: str
    ring: str
    description: str
    drivers: tuple[CapabilityDriver, ...]
    seats: Mapping[str, BrowserSeatSpec] = field(default_factory=dict[str, BrowserSeatSpec])
    allow_cross_ring_escalation: bool = False

    def __post_init__(self) -> None:
        _require_non_blank(self.capability_id, "capability_id")
        _require_non_blank(self.ring, "ring")
        _require_non_blank(self.description, "description")
        if self.allow_cross_ring_escalation:
            raise RingIsolationError("cross-ring escalation is forbidden on capability ladders")
        if not self.drivers:
            raise InvalidLadderError("capability ladder must declare at least one driver")
        _validate_ladder_seats(self.ring, self.seats)
        _validate_ladder_drivers(self.ring, self.drivers, self.seats)


def _validate_ladder_seats(ring: str, seats: Mapping[str, BrowserSeatSpec]) -> None:
    for seat_key, spec in seats.items():
        if spec.seat_id != seat_key:
            raise InvalidLadderError(
                f"seat key {seat_key!r} does not match spec.seat_id {spec.seat_id!r}"
            )
        if spec.ring != ring:
            raise RingIsolationError(
                f"seat {spec.seat_id!r} ring {spec.ring!r} does not match ladder ring {ring!r}"
            )


def _validate_ladder_drivers(
    ring: str,
    drivers: tuple[CapabilityDriver, ...],
    seats: Mapping[str, BrowserSeatSpec],
) -> None:
    seen_ids: set[str] = set()
    prev_rank = -1
    for driver in drivers:
        if driver.id in seen_ids:
            raise InvalidLadderError(f"duplicate driver id {driver.id!r}")
        seen_ids.add(driver.id)
        if driver.ring != ring:
            raise RingIsolationError(
                f"driver {driver.id!r} ring {driver.ring!r} does not match ladder ring {ring!r}"
            )
        rank = DRIVER_KIND_RANK[driver.kind]
        if rank < prev_rank:
            raise InvalidLadderError(
                f"driver {driver.id!r} ({driver.kind}) violates least-intrusive ordering"
            )
        prev_rank = rank
        if driver.seat_id is not None and driver.seat_id not in seats:
            raise SeatNotFoundError(
                f"driver {driver.id!r} references undeclared seat {driver.seat_id!r}"
            )


@dataclass(frozen=True)
class DriverSelection:
    """Resolved execution driver and fallback trace."""

    driver: CapabilityDriver
    fallback_index: int
    skipped_driver_ids: tuple[str, ...]
    seat_id: str | None


@dataclass(frozen=True)
class SeatRuntimeState:
    """Immutable runtime state of a single managed browser seat."""

    spec: BrowserSeatSpec
    auth_state: SeatAuthState = "authenticated"
    lease_owner: str | None = None
    lease_expires_at: int | None = None
    last_activity_at: int = 0
    vnc_escalation_active: bool = False
    queued_intents: tuple[str, ...] = ()
    auth_expired_reason: str | None = None

    def __post_init__(self) -> None:
        _validate_timestamp(self.last_activity_at)
        if self.lease_expires_at is not None:
            _validate_timestamp(self.lease_expires_at)


@dataclass(frozen=True)
class VncEscalationTicket:
    """Human re-authentication ticket returned when escalating to VNC."""

    seat_id: str
    ring: str
    vnc_endpoint: str
    intent_id: str
    queued_intents: tuple[str, ...]
    escalated_at: int
    max_wait_seconds: int


@dataclass(frozen=True)
class SeatPoolState:
    """Immutable pool of ring-isolated managed browser seats."""

    seats: Mapping[str, SeatRuntimeState] = field(default_factory=dict[str, SeatRuntimeState])

    @classmethod
    def from_specs(cls, specs: Sequence[BrowserSeatSpec], now: int = 0) -> SeatPoolState:
        """Create a fresh authenticated seat pool from seat specifications."""
        validated_now = _validate_timestamp(now)
        seat_map: dict[str, SeatRuntimeState] = {}
        for spec in specs:
            if spec.seat_id in seat_map:
                raise InvalidLadderError(f"duplicate browser seat_id {spec.seat_id!r}")
            seat_map[spec.seat_id] = SeatRuntimeState(spec=spec, last_activity_at=validated_now)
        return cls(seats=seat_map)


def _get_seat(pool: SeatPoolState, seat_id: str) -> SeatRuntimeState:
    seat = pool.seats.get(seat_id)
    if seat is None:
        raise SeatNotFoundError(f"unknown browser seat {seat_id!r}")
    return seat


def _with_seat(pool: SeatPoolState, updated: SeatRuntimeState) -> SeatPoolState:
    next_seats = dict(pool.seats)
    next_seats[updated.spec.seat_id] = updated
    return SeatPoolState(seats=next_seats)


def _is_lease_active(seat: SeatRuntimeState, now: int) -> bool:
    return (
        seat.lease_owner is not None
        and seat.lease_expires_at is not None
        and now < seat.lease_expires_at
    )


def _is_idle_expired(seat: SeatRuntimeState, now: int) -> bool:
    return not _is_lease_active(seat, now) and (
        now - seat.last_activity_at >= seat.spec.idle_ttl_seconds
    )


def _seat_ready_for_driver(
    driver: CapabilityDriver,
    ring: str,
    pool: SeatPoolState | None,
    now: int,
) -> bool:
    if pool is None or driver.seat_id is None:
        return True
    seat = pool.seats.get(driver.seat_id)
    if seat is not None and seat.spec.ring != ring:
        raise RingIsolationError(
            f"seat {seat.spec.seat_id!r} belongs to ring {seat.spec.ring!r}, not {ring!r}"
        )
    if driver.kind != "managed_browser":
        return True
    if seat is None:
        return False
    return (
        seat.auth_state == "authenticated"
        and not _is_lease_active(seat, now)
        and not _is_idle_expired(seat, now)
    )


def select_driver(
    ladder: CapabilityLadder,
    ring: str,
    *,
    unavailable_driver_ids: Collection[str] = (),
    pool: SeatPoolState | None = None,
    now: int = 0,
) -> DriverSelection:
    """Resolve the least-intrusive eligible driver on a ladder without crossing rings."""
    validated_now = _validate_timestamp(now)
    if ring != ladder.ring:
        raise RingIsolationError(
            f"cannot resolve ladder {ladder.capability_id!r} (ring {ladder.ring!r}) "
            f"for ring {ring!r}"
        )
    unavailable = frozenset(unavailable_driver_ids)
    skipped: list[str] = []
    for index, driver in enumerate(ladder.drivers):
        if not driver.enabled or driver.id in unavailable:
            skipped.append(driver.id)
            continue
        if not _seat_ready_for_driver(driver, ring, pool, validated_now):
            skipped.append(driver.id)
            continue
        return DriverSelection(
            driver=driver,
            fallback_index=index,
            skipped_driver_ids=tuple(skipped),
            seat_id=driver.seat_id,
        )
    raise NoAvailableDriverError(
        f"no eligible driver available for capability {ladder.capability_id!r} in ring {ring!r}"
    )


def select_keep_alive(
    driver: CapabilityDriver,
    seat: SeatRuntimeState | None = None,
    *,
    now: int = 0,
) -> KeepAliveKind:
    """Select the least-intrusive keep-alive strategy for a driver and optional seat."""
    validated_now = _validate_timestamp(now)
    if seat is None:
        return driver.keep_alive
    if seat.spec.ring != driver.ring:
        raise RingIsolationError(
            f"driver ring {driver.ring!r} does not match seat ring {seat.spec.ring!r}"
        )
    if seat.auth_state in ("needs_auth", "expired") or _is_idle_expired(seat, validated_now):
        return "human_reauth"
    if KEEP_ALIVE_KIND_RANK[driver.keep_alive] <= KEEP_ALIVE_KIND_RANK[seat.spec.keep_alive]:
        return driver.keep_alive
    return seat.spec.keep_alive


def checkout_seat(
    pool: SeatPoolState,
    seat_id: str,
    ring: str,
    lease_owner: str,
    now: int,
) -> tuple[SeatPoolState, SeatRuntimeState]:
    """Exclusively check out a ring-isolated browser seat with lease expiry enforcement."""
    validated_now = _validate_timestamp(now)
    _require_non_blank(lease_owner, "lease_owner")
    seat = _get_seat(pool, seat_id)
    if seat.spec.ring != ring:
        raise RingIsolationError(
            f"seat {seat_id!r} is bound to ring {seat.spec.ring!r}; "
            f"checkout denied for ring {ring!r}"
        )
    if seat.auth_state != "authenticated" or _is_idle_expired(seat, validated_now):
        raise SeatAuthRequiredError(f"seat {seat_id!r} requires authentication before checkout")
    if _is_lease_active(seat, validated_now) and seat.lease_owner != lease_owner:
        raise SeatUnavailableError(
            f"seat {seat_id!r} is exclusively leased by {seat.lease_owner!r} "
            f"until {seat.lease_expires_at}"
        )
    updated = replace(
        seat,
        lease_owner=lease_owner,
        lease_expires_at=validated_now + seat.spec.lease_ttl_seconds,
        last_activity_at=validated_now,
    )
    return _with_seat(pool, updated), updated


def release_seat(
    pool: SeatPoolState,
    seat_id: str,
    ring: str,
    lease_owner: str,
    now: int,
) -> tuple[SeatPoolState, SeatRuntimeState]:
    """Release an active browser seat lease held by lease_owner within its bound ring."""
    validated_now = _validate_timestamp(now)
    _require_non_blank(lease_owner, "lease_owner")
    seat = _get_seat(pool, seat_id)
    if seat.spec.ring != ring:
        raise RingIsolationError(
            f"seat {seat_id!r} is bound to ring {seat.spec.ring!r}; "
            f"release denied for ring {ring!r}"
        )
    if seat.lease_owner != lease_owner or not _is_lease_active(seat, validated_now):
        raise SeatOwnershipError(
            f"cannot release seat {seat_id!r}: no active lease held by {lease_owner!r}"
        )
    updated = replace(
        seat,
        lease_owner=None,
        lease_expires_at=None,
        last_activity_at=validated_now,
    )
    return _with_seat(pool, updated), updated


def mark_auth_expired(
    pool: SeatPoolState,
    seat_id: str,
    ring: str,
    now: int,
    reason: str = "session_expired",
) -> tuple[SeatPoolState, SeatRuntimeState]:
    """Mark a ring-isolated browser seat as auth-expired and revoke any active lease."""
    validated_now = _validate_timestamp(now)
    _require_non_blank(reason, "reason")
    seat = _get_seat(pool, seat_id)
    if seat.spec.ring != ring:
        raise RingIsolationError(
            f"seat {seat_id!r} is bound to ring {seat.spec.ring!r}; "
            f"auth expiry denied for ring {ring!r}"
        )
    updated = replace(
        seat,
        auth_state="expired",
        lease_owner=None,
        lease_expires_at=None,
        last_activity_at=validated_now,
        auth_expired_reason=reason,
    )
    return _with_seat(pool, updated), updated


def escalate_human_vnc(
    pool: SeatPoolState,
    seat_id: str,
    ring: str,
    intent_id: str,
    now: int,
) -> tuple[SeatPoolState, VncEscalationTicket]:
    """Transition a seat to needs_auth, queue the intent, and issue a human VNC ticket."""
    validated_now = _validate_timestamp(now)
    _require_non_blank(intent_id, "intent_id")
    seat = _get_seat(pool, seat_id)
    if seat.spec.ring != ring:
        raise RingIsolationError(
            f"seat {seat_id!r} is bound to ring {seat.spec.ring!r}; "
            f"VNC escalation denied for ring {ring!r}"
        )
    vnc = seat.spec.vnc_escalation
    if not vnc.enabled or vnc.vnc_endpoint is None:
        raise VncEscalationDisabledError(f"VNC escalation is disabled for seat {seat_id!r}")
    queued = (
        seat.queued_intents
        if intent_id in seat.queued_intents
        else (*seat.queued_intents, intent_id)
    )
    updated = replace(
        seat,
        auth_state="needs_auth",
        lease_owner=None,
        lease_expires_at=None,
        last_activity_at=validated_now,
        vnc_escalation_active=True,
        queued_intents=queued,
    )
    ticket = VncEscalationTicket(
        seat_id=seat_id,
        ring=ring,
        vnc_endpoint=vnc.vnc_endpoint,
        intent_id=intent_id,
        queued_intents=queued,
        escalated_at=validated_now,
        max_wait_seconds=vnc.max_wait_seconds,
    )
    return _with_seat(pool, updated), ticket


def complete_human_reauth(
    pool: SeatPoolState,
    seat_id: str,
    ring: str,
    now: int,
) -> tuple[SeatPoolState, tuple[str, ...]]:
    """Restore seat authentication after human VNC login and return queued intents to resume."""
    validated_now = _validate_timestamp(now)
    seat = _get_seat(pool, seat_id)
    if seat.spec.ring != ring:
        raise RingIsolationError(
            f"seat {seat_id!r} is bound to ring {seat.spec.ring!r}; "
            f"re-auth denied for ring {ring!r}"
        )
    if (
        seat.auth_state == "authenticated"
        and not seat.vnc_escalation_active
        and not _is_idle_expired(seat, validated_now)
    ):
        raise CapabilityLadderError(
            f"seat {seat_id!r} is already authenticated and does not require re-auth"
        )
    resumed = seat.queued_intents
    updated = replace(
        seat,
        auth_state="authenticated",
        lease_owner=None,
        lease_expires_at=None,
        last_activity_at=validated_now,
        vnc_escalation_active=False,
        queued_intents=(),
        auth_expired_reason=None,
    )
    return _with_seat(pool, updated), resumed
