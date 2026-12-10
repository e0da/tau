"""`bus.state`: tracked values under keys, changed by partial update under compare-and-set."""

from __future__ import annotations

import json

from tau.adapters.bus_nats import NatsBus, run_with
from tau.app.bus import connection
from tau.contracts.bus import BusError
from tau.domain.bus import Json, canonical_json, merge_patch, new_envelope, state_changed


def get(key: str) -> str | None:
    value, _ = run_with(connection.get(), lambda bus: bus.state_get(key))
    return None if value is None else value.decode()


def _parse(raw: str, what: str) -> Json:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as err:
        raise BusError(f"{what} is not JSON: {raw!r}") from err


def update(publisher: str, key: str, patch: str) -> bool:
    """Apply a JSON Merge Patch under compare-and-set; publish the whole value only on change.

    A stale write re-reads and re-applies the patch, so concurrent updates to different fields
    both land (model-0007 invariant 2).
    """
    change = _parse(patch, "patch")

    async def go(bus: NatsBus) -> bool:
        while True:
            current, revision = await bus.state_get(key)
            before = None if current is None else _parse(current.decode(), f"stored {key!r}")
            new = canonical_json(merge_patch(before, change)).encode()
            if not state_changed(current, new):
                return False
            if await bus.state_put(key, new, revision):
                await bus.publish(new_envelope(f"state.{key}", publisher, new.decode()))
                return True

    return run_with(connection.get(), go)
