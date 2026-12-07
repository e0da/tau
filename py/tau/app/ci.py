"""Resource-oriented CI telemetry actions (`ci.stats`, `ci.emit`)."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.gh_telemetry import emit_telemetry_event, fetch_recent_telemetry
from tau.domain.ci_stats import render_summary_table, summarize_events


def stats(*, repo: str = "e0da/tau", limit: int = 30) -> str:
    """Fetch recent CI telemetry artifacts and render a summary table."""
    events = fetch_recent_telemetry(repo, limit)
    return render_summary_table(summarize_events(events))


def emit(root: Path, *, start_ms: int, output: str = ".tau-cache/ci-telemetry.jsonl") -> Path:
    """Emit and validate a CI telemetry JSONL event."""
    return emit_telemetry_event(root, start_ms, root / output)
