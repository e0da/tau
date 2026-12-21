"""Crash-safe append-only JSONL adapter for managed browser seat pools (#667)."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from tau.adapters.fsync import fsync as default_fsync
from tau.contracts.capability_ladder import (
    VALID_SEAT_EVENT_KINDS,
    SeatPoolEvent,
    SeatPoolStoreError,
)
from tau.domain.capability_ladder import (
    KEEP_ALIVE_KIND_RANK,
    BrowserSeatSpec,
    CapabilityLadderError,
    KeepAliveKind,
    SeatAuthState,
    SeatPoolState,
    SeatRuntimeState,
    VncEscalationPolicy,
    checkout_seat,
    complete_human_reauth,
    escalate_human_vnc,
    mark_auth_expired,
    release_seat,
)

_VALID_AUTH_STATES: frozenset[str] = frozenset({"authenticated", "needs_auth", "expired"})
_VALID_KEEP_ALIVE_KINDS: frozenset[str] = frozenset(KEEP_ALIVE_KIND_RANK)


def _validate_timestamp(
    value: object,
    *,
    field_name: str = "now",
    line_number: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SeatPoolStoreError(
            f"field {field_name!r} must be a non-negative integer, got {value!r}",
            line_number=line_number,
        )
    return value


def _require_strict_int(
    mapping: dict[str, object],
    field_name: str,
    line_number: int,
) -> int:
    value = mapping.get(field_name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise SeatPoolStoreError(
            f"field {field_name!r} must be an integer, got {value!r}",
            line_number=line_number,
        )
    return value


def _require_bool(mapping: dict[str, object], field_name: str, line_number: int) -> bool:
    value = mapping.get(field_name)
    if not isinstance(value, bool):
        raise SeatPoolStoreError(
            f"field {field_name!r} must be a boolean, got {type(value).__name__}",
            line_number=line_number,
        )
    return value


def _require_non_empty_str(
    mapping: dict[str, object],
    field_name: str,
    line_number: int,
) -> str:
    value = mapping.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise SeatPoolStoreError(
            f"field {field_name!r} must be a non-empty string",
            line_number=line_number,
        )
    return value


def _require_optional_non_empty_str(
    mapping: dict[str, object],
    field_name: str,
    line_number: int,
) -> str | None:
    value = mapping.get(field_name)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise SeatPoolStoreError(
            f"field {field_name!r} must be null or a non-empty string",
            line_number=line_number,
        )
    return value


def _require_object(
    mapping: dict[str, object],
    field_name: str,
    line_number: int,
) -> dict[str, object]:
    value = mapping.get(field_name)
    if not isinstance(value, dict):
        raise SeatPoolStoreError(
            f"field {field_name!r} must be a JSON object",
            line_number=line_number,
        )
    return cast(dict[str, object], value)


def _require_str_tuple(
    mapping: dict[str, object],
    field_name: str,
    line_number: int,
) -> tuple[str, ...]:
    value = mapping.get(field_name)
    if not isinstance(value, list):
        raise SeatPoolStoreError(
            f"field {field_name!r} must be a list of non-empty strings",
            line_number=line_number,
        )
    items: list[str] = []
    for elem in cast(list[object], value):
        if not isinstance(elem, str) or not elem.strip():
            raise SeatPoolStoreError(
                f"field {field_name!r} entries must be non-empty strings",
                line_number=line_number,
            )
        items.append(elem)
    return tuple(items)


def _validate_event_fields(event: SeatPoolEvent, *, line_number: int | None = None) -> None:
    if event.kind not in VALID_SEAT_EVENT_KINDS:
        raise SeatPoolStoreError(
            f"unknown seat event kind {event.kind!r}",
            line_number=line_number,
        )
    if not event.seat_id.strip():
        raise SeatPoolStoreError(
            "field 'seat_id' must be a non-empty string",
            line_number=line_number,
        )
    if not event.ring.strip():
        raise SeatPoolStoreError(
            "field 'ring' must be a non-empty string",
            line_number=line_number,
        )
    _validate_timestamp(event.now, field_name="now", line_number=line_number)
    _validate_event_kind_payload(event, line_number=line_number)


def _validate_event_kind_payload(
    event: SeatPoolEvent,
    *,
    line_number: int | None = None,
) -> None:
    if event.kind in ("checkout", "release"):
        if event.lease_owner is None or not event.lease_owner.strip():
            raise SeatPoolStoreError(
                f"{event.kind} event requires a non-empty 'lease_owner'",
                line_number=line_number,
            )
    elif event.kind == "auth_expired":
        if event.reason is not None and not event.reason.strip():
            raise SeatPoolStoreError(
                "auth_expired event 'reason' must be null or a non-empty string",
                line_number=line_number,
            )
    elif event.kind == "vnc_escalate" and (event.intent_id is None or not event.intent_id.strip()):
        raise SeatPoolStoreError(
            "vnc_escalate event requires a non-empty 'intent_id'",
            line_number=line_number,
        )


def _serialize_event(event: SeatPoolEvent) -> bytes:
    _validate_event_fields(event)
    record: dict[str, object] = {
        "intent_id": event.intent_id,
        "kind": event.kind,
        "lease_owner": event.lease_owner,
        "now": event.now,
        "reason": event.reason,
        "record_type": "event",
        "ring": event.ring,
        "seat_id": event.seat_id,
    }
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _serialize_seat_runtime(seat: SeatRuntimeState) -> dict[str, object]:
    _validate_timestamp(seat.last_activity_at, field_name="last_activity_at")
    if seat.lease_expires_at is not None:
        _validate_timestamp(seat.lease_expires_at, field_name="lease_expires_at")
    spec = seat.spec
    vnc = spec.vnc_escalation
    return {
        "auth_expired_reason": seat.auth_expired_reason,
        "auth_state": seat.auth_state,
        "last_activity_at": seat.last_activity_at,
        "lease_expires_at": seat.lease_expires_at,
        "lease_owner": seat.lease_owner,
        "queued_intents": list(seat.queued_intents),
        "spec": {
            "idle_ttl_seconds": spec.idle_ttl_seconds,
            "isolated_profile": spec.isolated_profile,
            "keep_alive": spec.keep_alive,
            "lease_ttl_seconds": spec.lease_ttl_seconds,
            "max_concurrency": spec.max_concurrency,
            "principal": spec.principal,
            "ring": spec.ring,
            "seat_id": spec.seat_id,
            "site_domain": spec.site_domain,
            "vnc_escalation": {
                "bypass_anti_bot": vnc.bypass_anti_bot,
                "enabled": vnc.enabled,
                "max_wait_seconds": vnc.max_wait_seconds,
                "pause_queued_intents": vnc.pause_queued_intents,
                "vnc_endpoint": vnc.vnc_endpoint,
            },
        },
        "vnc_escalation_active": seat.vnc_escalation_active,
    }


def _serialize_snapshot(state: SeatPoolState) -> bytes:
    seats_payload: dict[str, object] = {}
    for seat_key in sorted(state.seats):
        seat = state.seats[seat_key]
        if seat.spec.seat_id != seat_key:
            raise SeatPoolStoreError(
                f"seat key {seat_key!r} does not match spec.seat_id {seat.spec.seat_id!r}"
            )
        seats_payload[seat_key] = _serialize_seat_runtime(seat)
    record: dict[str, object] = {
        "record_type": "snapshot",
        "seats": seats_payload,
    }
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _parse_vnc_policy(raw: dict[str, object], line_number: int) -> VncEscalationPolicy:
    try:
        return VncEscalationPolicy(
            enabled=_require_bool(raw, "enabled", line_number),
            vnc_endpoint=_require_optional_non_empty_str(raw, "vnc_endpoint", line_number),
            max_wait_seconds=_require_strict_int(raw, "max_wait_seconds", line_number),
            pause_queued_intents=_require_bool(raw, "pause_queued_intents", line_number),
            bypass_anti_bot=_require_bool(raw, "bypass_anti_bot", line_number),
        )
    except CapabilityLadderError as exc:
        raise SeatPoolStoreError(str(exc), line_number=line_number) from exc


def _parse_seat_spec(raw: dict[str, object], line_number: int) -> BrowserSeatSpec:
    keep_alive_raw = _require_non_empty_str(raw, "keep_alive", line_number)
    if keep_alive_raw not in _VALID_KEEP_ALIVE_KINDS:
        raise SeatPoolStoreError(
            f"unknown keep_alive kind {keep_alive_raw!r}",
            line_number=line_number,
        )
    vnc_raw = _require_object(raw, "vnc_escalation", line_number)
    vnc_policy = _parse_vnc_policy(vnc_raw, line_number)
    try:
        return BrowserSeatSpec(
            seat_id=_require_non_empty_str(raw, "seat_id", line_number),
            ring=_require_non_empty_str(raw, "ring", line_number),
            principal=_require_non_empty_str(raw, "principal", line_number),
            site_domain=_require_non_empty_str(raw, "site_domain", line_number),
            idle_ttl_seconds=_require_strict_int(raw, "idle_ttl_seconds", line_number),
            lease_ttl_seconds=_require_strict_int(raw, "lease_ttl_seconds", line_number),
            keep_alive=cast(KeepAliveKind, keep_alive_raw),
            vnc_escalation=vnc_policy,
            isolated_profile=_require_bool(raw, "isolated_profile", line_number),
            max_concurrency=_require_strict_int(raw, "max_concurrency", line_number),
        )
    except CapabilityLadderError as exc:
        raise SeatPoolStoreError(str(exc), line_number=line_number) from exc


def _parse_seat_runtime(
    seat_key: str,
    raw: dict[str, object],
    line_number: int,
) -> SeatRuntimeState:
    spec_raw = _require_object(raw, "spec", line_number)
    spec = _parse_seat_spec(spec_raw, line_number)
    if spec.seat_id != seat_key:
        raise SeatPoolStoreError(
            f"seat key {seat_key!r} does not match spec.seat_id {spec.seat_id!r}",
            line_number=line_number,
        )
    auth_state_raw = _require_non_empty_str(raw, "auth_state", line_number)
    if auth_state_raw not in _VALID_AUTH_STATES:
        raise SeatPoolStoreError(
            f"unknown auth_state {auth_state_raw!r}",
            line_number=line_number,
        )
    lease_expires_raw = raw.get("lease_expires_at")
    lease_expires_at = (
        None
        if lease_expires_raw is None
        else _validate_timestamp(
            lease_expires_raw,
            field_name="lease_expires_at",
            line_number=line_number,
        )
    )
    last_activity_at = _validate_timestamp(
        raw.get("last_activity_at"),
        field_name="last_activity_at",
        line_number=line_number,
    )
    return SeatRuntimeState(
        spec=spec,
        auth_state=cast(SeatAuthState, auth_state_raw),
        lease_owner=_require_optional_non_empty_str(raw, "lease_owner", line_number),
        lease_expires_at=lease_expires_at,
        last_activity_at=last_activity_at,
        vnc_escalation_active=_require_bool(raw, "vnc_escalation_active", line_number),
        queued_intents=_require_str_tuple(raw, "queued_intents", line_number),
        auth_expired_reason=_require_optional_non_empty_str(
            raw, "auth_expired_reason", line_number
        ),
    )


def _parse_snapshot_mapping(mapping: dict[str, object], line_number: int) -> SeatPoolState:
    seats_raw = _require_object(mapping, "seats", line_number)
    seats: dict[str, SeatRuntimeState] = {}
    for seat_key, seat_obj in seats_raw.items():
        if not isinstance(seat_obj, dict):
            raise SeatPoolStoreError(
                f"seat entry {seat_key!r} must be a JSON object",
                line_number=line_number,
            )
        seats[seat_key] = _parse_seat_runtime(
            seat_key,
            cast(dict[str, object], seat_obj),
            line_number,
        )
    return SeatPoolState(seats=seats)


def _parse_event_mapping(mapping: dict[str, object], line_number: int) -> SeatPoolEvent:
    kind_raw = _require_non_empty_str(mapping, "kind", line_number)
    if kind_raw not in VALID_SEAT_EVENT_KINDS:
        raise SeatPoolStoreError(
            f"unknown seat event kind {kind_raw!r}",
            line_number=line_number,
        )
    seat_id = _require_non_empty_str(mapping, "seat_id", line_number)
    ring = _require_non_empty_str(mapping, "ring", line_number)
    now = _validate_timestamp(mapping.get("now"), field_name="now", line_number=line_number)
    lease_owner = _require_optional_non_empty_str(mapping, "lease_owner", line_number)
    reason = _require_optional_non_empty_str(mapping, "reason", line_number)
    intent_id = _require_optional_non_empty_str(mapping, "intent_id", line_number)
    event = SeatPoolEvent(
        kind=kind_raw,
        seat_id=seat_id,
        ring=ring,
        now=now,
        lease_owner=lease_owner,
        reason=reason,
        intent_id=intent_id,
    )
    _validate_event_fields(event, line_number=line_number)
    return event


def _parse_line(
    raw_line: bytes,
    line_number: int,
) -> tuple[str, SeatPoolState | SeatPoolEvent]:
    if not raw_line.endswith(b"\n"):
        raise SeatPoolStoreError(
            "truncated line missing trailing newline",
            line_number=line_number,
        )
    try:
        decoded = raw_line.decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError as exc:
        raise SeatPoolStoreError(
            f"invalid UTF-8: {exc.reason}",
            line_number=line_number,
        ) from exc
    if not decoded:
        raise SeatPoolStoreError("empty store line", line_number=line_number)
    try:
        parsed: object = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise SeatPoolStoreError(
            f"malformed JSON: {exc.msg}",
            line_number=line_number,
        ) from exc
    if not isinstance(parsed, dict):
        raise SeatPoolStoreError("store line must be a JSON object", line_number=line_number)
    mapping = cast(dict[str, object], parsed)
    record_type = mapping.get("record_type")
    if record_type == "snapshot":
        return "snapshot", _parse_snapshot_mapping(mapping, line_number)
    if record_type == "event":
        return "event", _parse_event_mapping(mapping, line_number)
    raise SeatPoolStoreError(
        f"unknown record_type {record_type!r}",
        line_number=line_number,
    )


def apply_seat_event(pool: SeatPoolState, event: SeatPoolEvent) -> SeatPoolState:
    """Apply a single durable seat-pool transition event through the pure domain model."""
    if event.kind == "checkout":
        next_pool, _ = checkout_seat(
            pool,
            event.seat_id,
            event.ring,
            event.lease_owner or "",
            event.now,
        )
    elif event.kind == "release":
        next_pool, _ = release_seat(
            pool,
            event.seat_id,
            event.ring,
            event.lease_owner or "",
            event.now,
        )
    elif event.kind == "auth_expired":
        next_pool, _ = mark_auth_expired(
            pool,
            event.seat_id,
            event.ring,
            event.now,
            reason=event.reason or "session_expired",
        )
    elif event.kind == "vnc_escalate":
        next_pool, _ = escalate_human_vnc(
            pool,
            event.seat_id,
            event.ring,
            event.intent_id or "",
            event.now,
        )
    else:
        next_pool, _ = complete_human_reauth(
            pool,
            event.seat_id,
            event.ring,
            event.now,
        )
    return next_pool


def _ensure_regular_file_target(path: Path) -> None:
    if path.exists() and (path.is_dir() or not path.is_file()):
        raise SeatPoolStoreError(f"seat pool store path is not a file: {path}")


class JsonlSeatPoolStore:
    """Crash-safe append-only JSONL adapter implementing ``SeatPoolStore[SeatPoolState]``."""

    def __init__(self, path: Path, *, fsync: Callable[[int], None] = default_fsync) -> None:
        self._path = path
        self._fsync = fsync

    @property
    def path(self) -> Path:
        return self._path

    @property
    def _lock_path(self) -> Path:
        return self._path.with_suffix(self._path.suffix + ".lock")

    @contextmanager
    def _locked(self, *, exclusive: bool) -> Generator[None]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        with self._lock_path.open("a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), mode)
            try:
                yield
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def _append_bytes(self, encoded: bytes) -> None:
        _ensure_regular_file_target(self._path)
        try:
            with self._locked(exclusive=True), self._path.open("ab") as fh:
                fh.write(encoded)
                fh.flush()
                self._fsync(fh.fileno())
        except OSError as exc:
            raise SeatPoolStoreError(
                f"failed to append seat pool store {self._path}: {exc}"
            ) from exc

    def _read_raw_lines_locked(self) -> list[bytes]:
        if not self._path.exists():
            return []
        _ensure_regular_file_target(self._path)
        try:
            with self._locked(exclusive=False):
                if not self._path.exists():
                    return []
                raw = self._path.read_bytes()
        except OSError as exc:
            raise SeatPoolStoreError(f"failed to read seat pool store {self._path}: {exc}") from exc
        return raw.splitlines(keepends=True)

    def _load_records(self) -> list[tuple[str, SeatPoolState | SeatPoolEvent]]:
        raw_lines = self._read_raw_lines_locked()
        return [
            _parse_line(raw_line, line_number)
            for line_number, raw_line in enumerate(raw_lines, start=1)
        ]

    def save_state(self, state: SeatPoolState) -> None:
        """Append a full seat-pool snapshot record and fsync it to disk."""
        self._append_bytes(_serialize_snapshot(state))

    def append_event(self, event: SeatPoolEvent) -> None:
        """Append one seat-pool transition event and fsync it to disk."""
        self._append_bytes(_serialize_event(event))

    def load_events(self) -> tuple[SeatPoolEvent, ...]:
        """Load all persisted seat-pool events in order, failing closed on corruption."""
        records = self._load_records()
        return tuple(
            cast(SeatPoolEvent, payload)
            for record_type, payload in records
            if record_type == "event"
        )

    def load_state(self) -> SeatPoolState | None:
        """Reconstruct seat-pool state from the latest snapshot plus subsequent events."""
        records = self._load_records()
        if not records:
            return None
        pool: SeatPoolState | None = None
        for record_type, payload in records:
            if record_type == "snapshot":
                pool = cast(SeatPoolState, payload)
            elif pool is not None:
                pool = apply_seat_event(pool, cast(SeatPoolEvent, payload))
        if pool is None:
            raise SeatPoolStoreError(
                "cannot load state without a snapshot; call save_state or replay(specs)"
            )
        return pool

    def replay(
        self,
        specs: Sequence[BrowserSeatSpec],
        *,
        now: int = 0,
    ) -> SeatPoolState:
        """Reconstruct seat-pool state from initial specs by replaying all journaled events."""
        validated_now = _validate_timestamp(now, field_name="now")
        pool = SeatPoolState.from_specs(specs, now=validated_now)
        for event in self.load_events():
            pool = apply_seat_event(pool, event)
        return pool
