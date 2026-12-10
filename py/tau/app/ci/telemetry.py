"""`ci.telemetry`: the JSONL events each CI run emits."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.gh_telemetry import emit_telemetry_event, fetch_recent_telemetry
from tau.domain.ci_stats import JobSummary, summarize_events


def list(*, repo: str = "e0da/tau", limit: int = 30) -> tuple[JobSummary, ...]:
    """Summarize each job over the recent CI telemetry artifacts."""
    return tuple(summarize_events(fetch_recent_telemetry(repo, limit)))


def create(root: Path, *, start_ms: int, output: str = ".tau-cache/ci-telemetry.jsonl") -> Path:
    """Emit and validate a CI telemetry JSONL event."""
    return emit_telemetry_event(root, start_ms, root / output)
