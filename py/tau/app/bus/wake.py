"""`bus.wake`: event-driven TauBus-to-harness wake/steer dispatcher and correlated ACK store."""

from __future__ import annotations

import json
from dataclasses import replace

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


async def status(member: str, *, bus: Bus) -> dict[str, Json]:
    """Return the member's binding and retained native and receiver evidence."""
    member_id = parse_member(member)
    binding = await get(member_id, bus=bus)
    ack_record, _ = await _load_json_dict(_ack_state_key(member_id), bus)
    retained = await bus.receiver_acks(member_id)
    ack: dict[str, Json] = {}
    if ack_record is not None:
        ack = {
            key: value
            for key, value in ack_record.items()
            if key not in ("receiver_ack", "receiver_acks")
        }
    if retained:
        ack["receiver_acks"] = {message_id: timestamp for message_id, timestamp in retained.items()}
    binding_json: Json = json.loads(json.dumps(binding.to_dict())) if binding is not None else None
    return {"member_id": member_id, "binding": binding_json, "ack": ack or None}
