"""`ci.telemetry`: the JSONL events each CI run emits."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from tau.adapters.config import journal_token
from tau.adapters.gh_telemetry import emit_telemetry_event, fetch_recent_telemetry
from tau.adapters.journal_http import HttpJournalClient
from tau.contracts.journal import JournalClient
from tau.domain.ci_stats import JobSummary, summarize_events
from tau.domain.journal_telemetry import (
    is_valid_visibility,
    journal_records_to_telemetry_events,
    telemetry_event_to_journal_record,
)


def _resolve_journal_client(
    journal_client: JournalClient | None,
    journal_url: str | None,
) -> JournalClient | None:
    if journal_client is not None:
        return journal_client
    if journal_url:
        return HttpJournalClient(journal_url, token=journal_token())
    return None


def list(
    *,
    repo: str = "e0da/tau",
    limit: int = 30,
    journal_client: JournalClient | None = None,
    journal_url: str | None = None,
) -> tuple[JobSummary, ...]:
    """Summarize recent CI telemetry (from journal when configured, else artifacts)."""
    client = _resolve_journal_client(journal_client, journal_url)
    if client is not None:
        events = journal_records_to_telemetry_events(client.query(), repo=repo)
        return tuple(summarize_events(events[-limit:]))
    return tuple(summarize_events(fetch_recent_telemetry(repo, limit)))


def create(
    root: Path,
    *,
    start_ms: int,
    output: str = ".tau-cache/ci-telemetry.jsonl",
    journal_client: JournalClient | None = None,
    journal_url: str | None = None,
    visibility: str | None = None,
) -> Path:
    """Emit and validate a CI telemetry JSONL event, optionally capturing it to the journal."""
    client = _resolve_journal_client(journal_client, journal_url)
    if client is not None and not is_valid_visibility(visibility):
        raise ValueError(
            "Explicit visibility ('public' or 'private:<scope>') is required for journal capture"
        )
    path = emit_telemetry_event(root, start_ms, root / output)
    if client is not None and visibility is not None:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if lines:
            event = cast(dict[str, Any], json.loads(lines[-1]))
            record = telemetry_event_to_journal_record(event, visibility=visibility)
            client.capture(record)
    return path
