"""BusLaneStore adapter (TEP-0346 D4): persists lane records atomically in Bus KV."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, cast

from tau.contracts.bus import Bus
from tau.contracts.lane import Handoff, LaneRecord, LaneState, ResourceKind, ResourceRef, WaitReason

_REGISTRY_KEY = "lane.registry"
_MAX_CAS_ATTEMPTS = 8


def _encode_lane(record: LaneRecord) -> dict[str, object]:
    return {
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


def _decode_lane(data: dict[str, Any]) -> LaneRecord:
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


def _decode_registry(raw: bytes | None) -> dict[str, LaneRecord]:
    if raw is None:
        return {}
    loaded: Any = json.loads(raw)
    if not isinstance(loaded, dict):
        raise ValueError("corrupt lane.registry payload in Bus KV")
    entries = cast(dict[str, dict[str, Any]], loaded)
    return {str(k): _decode_lane(v) for k, v in entries.items()}


def _encode_registry(registry: dict[str, LaneRecord]) -> bytes:
    payload = {k: _encode_lane(registry[k]) for k in sorted(registry)}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def _resource_keys(record: LaneRecord) -> set[tuple[str | None, str, str]]:
    return {
        (None if r.kind == ResourceKind.PR else (r.host or record.host), r.kind, r.id)
        for r in record.resources
    }


def _has_claim_conflict(registry: dict[str, LaneRecord], candidate: LaneRecord) -> bool:
    if candidate.state == LaneState.RETIRED:
        return False
    wanted = _resource_keys(candidate)
    for existing in registry.values():
        if existing.state == LaneState.RETIRED or existing.lane_id == candidate.lane_id:
            continue
        if wanted & _resource_keys(existing):
            return True
    return False


class BusLaneStore:
    """LaneStore backed solely by a single authoritative Bus KV key (`lane.registry`) with CAS."""

    def __init__(self, bus_factory: Callable[[], AbstractAsyncContextManager[Bus]]) -> None:
        self._bus_factory = bus_factory

    async def _list_async(self) -> tuple[LaneRecord, ...]:
        async with self._bus_factory() as bus:
            raw, _rev = await bus.state_get(_REGISTRY_KEY)
        registry = _decode_registry(raw)
        return tuple(registry[k] for k in sorted(registry))

    async def _get_async(self, lane_id: str) -> LaneRecord | None:
        async with self._bus_factory() as bus:
            raw, _rev = await bus.state_get(_REGISTRY_KEY)
        return _decode_registry(raw).get(lane_id)

    async def _create_async(self, record: LaneRecord) -> bool:
        async with self._bus_factory() as bus:
            for _ in range(_MAX_CAS_ATTEMPTS):
                raw, rev = await bus.state_get(_REGISTRY_KEY)
                registry = _decode_registry(raw)
                if record.lane_id in registry or _has_claim_conflict(registry, record):
                    return False
                registry[record.lane_id] = record
                if await bus.state_put(_REGISTRY_KEY, _encode_registry(registry), rev) is not None:
                    return True
        raise RuntimeError(f"CAS conflict persisted creating {record.lane_id}")

    async def _update_if_async(self, expected: LaneRecord, updated: LaneRecord) -> bool:
        async with self._bus_factory() as bus:
            for _ in range(_MAX_CAS_ATTEMPTS):
                raw, rev = await bus.state_get(_REGISTRY_KEY)
                registry = _decode_registry(raw)
                if registry.get(expected.lane_id) != expected:
                    return False
                if _has_claim_conflict(registry, updated):
                    return False
                registry[updated.lane_id] = updated
                if await bus.state_put(_REGISTRY_KEY, _encode_registry(registry), rev) is not None:
                    return True
        raise RuntimeError(f"CAS conflict persisted updating {updated.lane_id}")

    async def _put_async(self, record: LaneRecord) -> None:
        async with self._bus_factory() as bus:
            for _ in range(_MAX_CAS_ATTEMPTS):
                raw, rev = await bus.state_get(_REGISTRY_KEY)
                registry = _decode_registry(raw)
                if _has_claim_conflict(registry, record):
                    raise ValueError(
                        f"lane {record.lane_id} claims a resource already owned by another lane"
                    )
                registry[record.lane_id] = record
                if await bus.state_put(_REGISTRY_KEY, _encode_registry(registry), rev) is not None:
                    return
        raise RuntimeError(f"CAS conflict persisted writing {record.lane_id}")

    def list_lanes(self) -> tuple[LaneRecord, ...]:
        return asyncio.run(self._list_async())

    def get_lane(self, lane_id: str) -> LaneRecord | None:
        return asyncio.run(self._get_async(lane_id))

    def create_lane(self, record: LaneRecord) -> bool:
        return asyncio.run(self._create_async(record))

    def update_lane_if(self, expected: LaneRecord, updated: LaneRecord) -> bool:
        return asyncio.run(self._update_if_async(expected, updated))

    def put_lane(self, record: LaneRecord) -> None:
        asyncio.run(self._put_async(record))
