"""`bus.state`: tracked values under keys, changed by partial update under compare-and-set."""

from __future__ import annotations

import json

from tau.contracts.bus import Bus, BusError
from tau.domain.bus import Json, canonical_json, merge_patch, new_envelope, state_changed


async def get(key: str, *, bus: Bus) -> str | None:
    value, _ = await bus.state_get(key)
    return None if value is None else value.decode()


def _parse(raw: str, what: str) -> Json:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as err:
        raise BusError(f"{what} is not JSON: {raw!r}") from err


async def update(publisher: str, key: str, patch: str, *, bus: Bus) -> bool:
    """Apply a JSON Merge Patch under compare-and-set; publish the whole value only on change.

    A stale write re-reads and re-applies the patch, so concurrent updates to different fields
    both land (model-0007 invariant 2).
    """
    change = _parse(patch, "patch")
    while True:
        current, revision = await bus.state_get(key)
        before = None if current is None else _parse(current.decode(), f"stored {key!r}")
        new = canonical_json(merge_patch(before, change)).encode()
        if not state_changed(current, new):
            return False
        if await bus.state_put(key, new, revision):
            await bus.publish(new_envelope(f"state.{key}", publisher, new.decode()))
            return True
