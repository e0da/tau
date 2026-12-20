"""`ci.telemetry`: durable journal events each CI run emits."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.config import journal_token
from tau.adapters.gh_telemetry import emit_telemetry_event, fetch_recent_telemetry
from tau.adapters.journal_http import HttpJournalClient
from tau.adapters.journal_outbox import OutboxJournalClient, default_journal_client
from tau.contracts.journal import JournalClient
from tau.domain.ci_stats import JobSummary, summarize_events
from tau.domain.journal import query_all
from tau.domain.journal_telemetry import (
    is_valid_visibility,
    journal_records_to_telemetry_events,
    telemetry_event_to_journal_record,
)


def _resolve_remote_client(
    journal_client: JournalClient | None,
    journal_url: str | None,
) -> JournalClient | None:
    if journal_client is not None:
        return journal_client
    if journal_url:
        return OutboxJournalClient(HttpJournalClient(journal_url, token=journal_token()))
    env_http = HttpJournalClient.from_env()
    if env_http is not None:
        return OutboxJournalClient(env_http)
    return None


def list(
    *,
    repo: str = "e0da/tau",
    limit: int = 30,
    journal_client: JournalClient | None = None,
    journal_url: str | None = None,
) -> tuple[JobSummary, ...]:
    """Summarize recent CI telemetry (from journal when configured, else artifacts)."""
    client = _resolve_remote_client(journal_client, journal_url)
    if client is not None:
        events = journal_records_to_telemetry_events(query_all(client), repo=repo)
        return tuple(summarize_events(events[-limit:]))
    return tuple(summarize_events(fetch_recent_telemetry(repo, limit)))


def create(
    root: Path,
    *,
    start_ms: int,
    output: str | None = None,
    journal_client: JournalClient | None = None,
    journal_url: str | None = None,
    visibility: str | None = None,
) -> Path:
    """Emit, validate, and capture a CI telemetry event to the durable journal."""
    if visibility is not None and not is_valid_visibility(visibility):
        raise ValueError(
            f"Explicit visibility ('public' or 'private:<scope>') is invalid: {visibility!r}"
        )
    remote_client = _resolve_remote_client(journal_client, journal_url)
    if remote_client is not None and not is_valid_visibility(visibility):
        raise ValueError(
            "Explicit visibility ('public' or 'private:<scope>') is required for journal capture"
        )
    client: JournalClient = remote_client if remote_client is not None else default_journal_client()
    effective_visibility = visibility if visibility is not None else "public"
    event = emit_telemetry_event(root, start_ms)
    record = telemetry_event_to_journal_record(event, visibility=effective_visibility)
    client.capture(record)
    return root / output if output else root
