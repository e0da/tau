"""`bus.state`: tracked values under keys, changed by partial update under compare-and-set."""

from __future__ import annotations

import json

from tau.contracts.bus import Bus, BusError
from tau.domain.bus import (
    Json,
    canonical_json,
    merge_patch,
    state_changed,
    state_envelope,
    unwrap_state,
)
from tau.domain.bus_wake import is_internal_wake_key

MAX_RETRIES = 16


async def get(key: str, *, bus: Bus) -> str | None:
    value, _ = await bus.state_get(key)
    return None if value is None else unwrap_state(value)[1]


def _parse(raw: str, what: str) -> Json:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as err:
        raise BusError(f"{what} is not JSON: {raw!r}") from err


async def update(
    publisher: str, key: str, patch: str, *, bus: Bus, max_retries: int = MAX_RETRIES
) -> bool:
    """Apply a JSON Merge Patch under bounded CAS; publish with the state revision as identity.

    A stale write re-reads and re-applies the patch, so concurrent updates to different fields
    both land (model-0007 invariant 2). Raises BusError if `max_retries` is exhausted.
    """
    if is_internal_wake_key(key):
        raise BusError(f"state key {key!r} is reserved for native wake metadata")
    change = _parse(patch, "patch")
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
            await bus.publish(state_envelope(key, publisher, new_body, new_rev))
            return True
    raise BusError(f"state.update({key!r}) exceeded {max_retries} CAS retries")
