"""`ci.telemetry`: the JSONL events each CI run emits."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from tau.adapters.gh_telemetry import emit_telemetry_event, fetch_recent_telemetry
from tau.contracts.journal import JournalClient
from tau.domain.ci_stats import JobSummary, summarize_events
from tau.domain.journal_telemetry import (
    journal_records_to_telemetry_events,
    telemetry_event_to_journal_record,
)


def list(
    *,
    repo: str = "e0da/tau",
    limit: int = 30,
    journal_client: JournalClient | None = None,
) -> tuple[JobSummary, ...]:
    """Summarize each job over recent CI telemetry (from journal when provided, else artifacts)."""
    if journal_client is not None:
        events = journal_records_to_telemetry_events(journal_client.query(), repo=repo)
        return tuple(summarize_events(events[-limit:]))
    return tuple(summarize_events(fetch_recent_telemetry(repo, limit)))


def create(
    root: Path,
    *,
    start_ms: int,
    output: str = ".tau-cache/ci-telemetry.jsonl",
    journal_client: JournalClient | None = None,
    visibility: str = "public",
) -> Path:
    """Emit and validate a CI telemetry JSONL event, optionally capturing it to the journal."""
    path = emit_telemetry_event(root, start_ms, root / output)
    if journal_client is not None:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if lines:
            event = cast(dict[str, Any], json.loads(lines[-1]))
            record = telemetry_event_to_journal_record(event, visibility=visibility)
            journal_client.capture(record)
    return path
