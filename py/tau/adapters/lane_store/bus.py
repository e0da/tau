"""BusLaneStore adapter (TEP-0346 D4): persists lane records and handoffs in Bus KV."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from tau.contracts.bus import Bus
from tau.contracts.lane import Handoff, LaneRecord, LaneState, ResourceRef, WaitReason

_KEY_PREFIX = "lane."
_INDEX_KEY = "lane._index"
_MAX_CAS_ATTEMPTS = 8


def _encode_lane(record: LaneRecord) -> bytes:
    payload: dict[str, object] = {
        "lane_id": record.lane_id,
        "task": record.task,
        "repo": record.repo,
        "harness": record.harness,
        "host": record.host,
        "state": str(record.state),
        "waiting_on": str(record.waiting_on) if record.waiting_on is not None else None,
        "resources": [
            {
                "kind": r.kind,
                "id": r.id,
                "host": r.host,
                "path_or_uri": r.path_or_uri,
            }
            for r in record.resources
        ],
        "handoff": (
            {
                "lane_id": record.handoff.lane_id,
                "summary": record.handoff.summary,
                "hand_off_to": record.handoff.hand_off_to,
                "open_prs": list(record.handoff.open_prs),
                "unpushed_branches": list(record.handoff.unpushed_branches),
            }
            if record.handoff is not None
            else None
        ),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def _decode_lane(raw: bytes) -> LaneRecord:
    data = json.loads(raw)
    raw_handoff = data.get("handoff")
    handoff = (
        Handoff(
            lane_id=str(raw_handoff["lane_id"]),
            summary=str(raw_handoff["summary"]),
            hand_off_to=str(raw_handoff["hand_off_to"])
            if raw_handoff.get("hand_off_to") is not None
            else None,
            open_prs=tuple(str(p) for p in raw_handoff.get("open_prs", ())),
            unpushed_branches=tuple(str(b) for b in raw_handoff.get("unpushed_branches", ())),
        )
        if raw_handoff is not None
        else None
    )
    resources = tuple(
        ResourceRef(
            kind=str(r["kind"]),
            id=str(r["id"]),
            host=str(r["host"]) if r.get("host") is not None else None,
            path_or_uri=str(r["path_or_uri"]) if r.get("path_or_uri") is not None else None,
        )
        for r in data.get("resources", ())
    )
    waiting_raw = data.get("waiting_on")
    return LaneRecord(
        lane_id=str(data["lane_id"]),
        task=str(data["task"]),
        repo=str(data["repo"]),
        harness=str(data["harness"]),
        host=str(data["host"]),
        state=LaneState(str(data["state"])),
        resources=resources,
        waiting_on=WaitReason(str(waiting_raw)) if waiting_raw is not None else None,
        handoff=handoff,
    )


class BusLaneStore:
    """LaneStore backed solely by Bus KV (`lane.<lane-id>` + `lane._index` with CAS)."""

    def __init__(self, bus_factory: Callable[[], AbstractAsyncContextManager[Bus]]) -> None:
        self._bus_factory = bus_factory

    async def _add_to_index(self, bus: Bus, lane_id: str) -> None:
        for _ in range(_MAX_CAS_ATTEMPTS):
            raw, rev = await bus.state_get(_INDEX_KEY)
            ids: set[str] = set(json.loads(raw)) if raw is not None else set()
            if lane_id in ids:
                return
            ids.add(lane_id)
            encoded = json.dumps(sorted(ids), separators=(",", ":")).encode()
            if await bus.state_put(_INDEX_KEY, encoded, rev) is not None:
                return
        raise RuntimeError(f"CAS conflict persisted updating {_INDEX_KEY}")

    async def _list_async(self) -> tuple[LaneRecord, ...]:
        async with self._bus_factory() as bus:
            raw_idx, _rev = await bus.state_get(_INDEX_KEY)
            if raw_idx is None:
                return ()
            lane_ids: list[str] = json.loads(raw_idx)
            records: list[LaneRecord] = []
            for lid in sorted(lane_ids):
                raw, _ = await bus.state_get(f"{_KEY_PREFIX}{lid}")
                if raw is not None:
                    records.append(_decode_lane(raw))
        return tuple(records)

    async def _get_async(self, lane_id: str) -> LaneRecord | None:
        async with self._bus_factory() as bus:
            raw, _rev = await bus.state_get(f"{_KEY_PREFIX}{lane_id}")
        return _decode_lane(raw) if raw is not None else None

    async def _create_async(self, record: LaneRecord) -> bool:
        key = f"{_KEY_PREFIX}{record.lane_id}"
        encoded = _encode_lane(record)
        async with self._bus_factory() as bus:
            new_rev = await bus.state_put(key, encoded, 0)
            if new_rev is None:
                return False
            await self._add_to_index(bus, record.lane_id)
        return True

    async def _put_async(self, record: LaneRecord) -> None:
        key = f"{_KEY_PREFIX}{record.lane_id}"
        encoded = _encode_lane(record)
        async with self._bus_factory() as bus:
            for _ in range(_MAX_CAS_ATTEMPTS):
                _raw, rev = await bus.state_get(key)
                new_rev = await bus.state_put(key, encoded, rev)
                if new_rev is not None:
                    await self._add_to_index(bus, record.lane_id)
                    return
        raise RuntimeError(f"CAS conflict persisted writing {key} after {_MAX_CAS_ATTEMPTS} tries")

    def list_lanes(self) -> tuple[LaneRecord, ...]:
        return asyncio.run(self._list_async())

    def get_lane(self, lane_id: str) -> LaneRecord | None:
        return asyncio.run(self._get_async(lane_id))

    def create_lane(self, record: LaneRecord) -> bool:
        return asyncio.run(self._create_async(record))

    def put_lane(self, record: LaneRecord) -> None:
        asyncio.run(self._put_async(record))
