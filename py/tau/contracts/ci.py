"""Typed contracts and outbound port for CI telemetry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class TelemetryRecord:
    run_id: str
    workflow: str
    job: str
    tier: str
    outcome: str
    duration_ms: int
    timestamp: str


class TelemetryPort(Protocol):
    """Port for fetching and emitting CI telemetry events."""

    def fetch_recent_telemetry(self, repo: str, limit: int) -> list[TelemetryRecord]: ...

    def emit_telemetry_event(self, root: Path, start_ms: int, output_path: Path) -> Path: ...
