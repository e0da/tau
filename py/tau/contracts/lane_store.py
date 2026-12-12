"""LaneStore port (TEP-0346 D4): persists lane records and handoffs in Bus KV."""

from __future__ import annotations

from typing import Protocol

from tau.contracts.lane import LaneRecord


class LaneStore(Protocol):
    """Port backed by Bus KV (keys under `lane.<lane-id>`)."""

    def list_lanes(self) -> tuple[LaneRecord, ...]:
        """Return all recorded lanes."""
        ...

    def get_lane(self, lane_id: str) -> LaneRecord | None:
        """Return one recorded lane, or None if absent."""
        ...

    def create_lane(self, record: LaneRecord) -> bool:
        """Conditionally create `record` only if absent (CAS revision 0). Return True if created."""
        ...

    def update_lane_if(self, expected: LaneRecord, updated: LaneRecord) -> bool:
        """Atomically replace `expected` with `updated` inside CAS iff current == expected."""
        ...

    def put_lane(self, record: LaneRecord) -> None:
        """Atomically persist `record` (compare-and-set in Bus KV)."""
        ...
