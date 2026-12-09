"""Resource-oriented CI telemetry actions (`ci.stats`, `ci.emit`)."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.ci import TelemetryPort
from tau.domain.ci_stats import CITelemetryEvent, render_summary_table, summarize_events


def stats(telemetry: TelemetryPort, *, repo: str = "e0da/tau", limit: int = 30) -> str:
    """Fetch recent CI telemetry artifacts and render a summary table."""
    records = telemetry.fetch_recent_telemetry(repo, limit)
    events = [
        CITelemetryEvent(
            run_id=r.run_id,
            workflow=r.workflow,
            job=r.job,
            tier=r.tier,
            outcome=r.outcome,
            duration_ms=r.duration_ms,
            timestamp=r.timestamp,
        )
        for r in records
    ]
    return render_summary_table(summarize_events(events))


def emit(
    telemetry: TelemetryPort,
    root: Path,
    *,
    start_ms: int,
    output: str = ".tau-cache/ci-telemetry.jsonl",
) -> Path:
    """Emit and validate a CI telemetry JSONL event."""
    return telemetry.emit_telemetry_event(root, start_ms, root / output)
