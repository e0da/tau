"""`bus.wake`: event-driven TauBus-to-harness wake/steer dispatcher and correlated ACK store."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from tau.contracts.bus import Bus, BusError
from tau.contracts.harness import (
    SessionBinding,
)
from tau.domain.bus import Json, canonical_json, parse_member
from tau.domain.bus_wake import (
    validate_binding,
)

_STATE_MAX_RETRIES = 16


def _ack_state_key(member: str) -> str:
    return f"wake.ack.{parse_member(member)}"


async def _load_json_dict(key: str, bus: Bus) -> tuple[dict[str, Json] | None, int]:
    raw, rev = await bus.state_get(key)
    if raw is None:
        return None, rev
    data: Json = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise BusError(f"corrupt bus wake state at {key}")
    return data, rev


async def _update_json_dict(
    key: str,
    updater: Callable[[dict[str, Json] | None], dict[str, Json]],
    bus: Bus,
) -> dict[str, Json]:
    """Read-modify-write under CAS: every conflict re-reads and merges the fresh KV revision."""
    for _ in range(_STATE_MAX_RETRIES):
        current, rev = await _load_json_dict(key, bus)
        updated = updater(current)
        payload = canonical_json(updated).encode("utf-8")
        if await bus.state_put(key, payload, rev) is not None:
            return updated
    raise BusError(f"failed to persist bus wake state at {key} after {_STATE_MAX_RETRIES} retries")


def _binding_state_key(member: str) -> str:
    return f"wake.binding.{parse_member(member)}"


def _binding_for_member(member: str, binding: SessionBinding) -> SessionBinding:
    validated = validate_binding(binding)
    if validated.member_id != member:
        raise BusError(f"binding member mismatch: expected {member}, got {validated.member_id}")
    return validated


def _parse_binding(raw: bytes, member: str) -> SessionBinding:
    data: Json = json.loads(raw.decode("utf-8"))
    match data:
        case {
            "member_id": str(member_id),
            "harness": str(harness),
            "session_id": str(session_id),
            "owning_endpoint": str(endpoint),
            "generation": int(generation),
        } if not isinstance(generation, bool):
            return _binding_for_member(
                member, SessionBinding(member_id, harness, session_id, endpoint, generation)
            )
        case _:
            raise BusError(f"corrupt session binding for {member}")


def _binding_for_link(
    proposed: SessionBinding, previous: SessionBinding | None, explicit_generation: bool
) -> SessionBinding:
    if previous is None:
        return proposed
    if not explicit_generation:
        return replace(proposed, generation=max(previous.generation + 1, proposed.generation))
    if proposed.generation < previous.generation:
        raise BusError(
            f"cannot roll back binding generation for {proposed.member_id} "
            f"from {previous.generation} to {proposed.generation}"
        )
    if proposed == previous:
        return previous
    if proposed.generation == previous.generation:
        raise BusError(f"changing binding for {proposed.member_id} requires a newer generation")
    return proposed


async def link(
    binding: SessionBinding, *, explicit_generation: bool = False, bus: Bus
) -> SessionBinding:
    """Persist a member's session binding with monotonic generation bump on CAS retry."""
    validated = validate_binding(binding)
    key = _binding_state_key(validated.member_id)
    for _ in range(_STATE_MAX_RETRIES):
        raw, rev = await bus.state_get(key)
        previous = _parse_binding(raw, validated.member_id) if raw is not None else None
        candidate = _binding_for_link(validated, previous, explicit_generation)
        if candidate is previous:
            return candidate
        record: dict[str, Json] = {
            "member_id": candidate.member_id,
            "harness": candidate.harness,
            "session_id": candidate.session_id,
            "owning_endpoint": candidate.owning_endpoint,
            "generation": candidate.generation,
        }
        payload = canonical_json(record).encode("utf-8")
        if await bus.state_put(key, payload, rev) is not None:
            return candidate
    raise BusError(f"failed to persist session binding for {validated.member_id}")


async def get(member: str, *, bus: Bus) -> SessionBinding | None:
    """Read a member's persisted session binding, or None if unbound."""
    member_id = parse_member(member)
    raw, _ = await bus.state_get(_binding_state_key(member_id))
    return None if raw is None else _parse_binding(raw, member_id)


async def update(member: str, message_ids: tuple[str, ...], *, bus: Bus) -> dict[str, Json]:
    """Persist committed receiver drain ACKs for `message_ids` under CAS merge."""
    member_id = parse_member(member)
    cleaned = [msg_id.strip() for msg_id in message_ids if msg_id.strip()]
    if not cleaned:
        return {}
    acked_at = datetime.now(tz=UTC).isoformat()

    def _merge(current: dict[str, Json] | None) -> dict[str, Json]:
        if current is None:
            current = {}
        current["member_id"] = member_id
        current["receiver_ack"] = {"message_ids": list(cleaned), "acked_at": acked_at}
        existing = current.get("receiver_acks")
        by_id: dict[str, Json] = dict(existing) if isinstance(existing, dict) else {}
        for msg_id in cleaned:
            by_id[msg_id] = acked_at
        current["receiver_acks"] = by_id
        return current

    return await _update_json_dict(_ack_state_key(member_id), _merge, bus)


async def status(member: str, *, bus: Bus) -> dict[str, Json]:
    """Return a member's session binding (`wake.binding.*`) and ACK record (`wake.ack.*`)."""
    member_id = parse_member(member)
    binding = await get(member_id, bus=bus)
    ack_record, _ = await _load_json_dict(_ack_state_key(member_id), bus)
    binding_json: Json = json.loads(json.dumps(binding.to_dict())) if binding is not None else None
    return {"member_id": member_id, "binding": binding_json, "ack": ack_record}
