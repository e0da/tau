"""`bus.state`: tracked values under keys, changed by partial update under compare-and-set."""

from __future__ import annotations

import json

from tau.adapters.bus_nats import NatsBus, run_with
from tau.app.bus import connection
from tau.contracts.bus import BusError
from tau.domain.bus import (
    Json,
    canonical_json,
    merge_patch,
    state_changed,
    state_envelope,
    unwrap_state,
)

MAX_RETRIES = 16


def get(key: str) -> str | None:
    value, _ = run_with(connection.get(), lambda bus: bus.state_get(key))
    return None if value is None else unwrap_state(value)[1]


def _parse(raw: str, what: str) -> Json:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as err:
        raise BusError(f"{what} is not JSON: {raw!r}") from err


def update(publisher: str, key: str, patch: str, *, max_retries: int = MAX_RETRIES) -> bool:
    """Apply a JSON Merge Patch under bounded CAS; publish with KV revision as event identity.

    A stale write re-reads and re-applies the patch, so concurrent updates to different fields
    both land (model-0007 invariant 2). Raises BusError if `max_retries` is exhausted.
    """
    change = _parse(patch, "patch")

    async def go(bus: NatsBus) -> bool:
        for _ in range(max_retries):
            current, revision = await bus.state_get(key)
            before_json = None if current is None else unwrap_state(current)[1]
            before = None if before_json is None else _parse(before_json, f"stored {key!r}")
            new_val = merge_patch(before, change)
            new_body = canonical_json(new_val)
            if not state_changed(
                None if before_json is None else before_json.encode(), new_body.encode()
            ):
                return False
            wrapped = canonical_json({"by": publisher, "value": new_val}).encode()
            new_rev = await bus.state_put(key, wrapped, revision)
            if new_rev is not None:
                env = state_envelope(key, publisher, new_body, new_rev)
                await bus.publish(env, transport_id=env.id)
                return True
        raise BusError(f"state.update({key!r}) exceeded {max_retries} CAS retries")

    return run_with(connection.get(), go)
