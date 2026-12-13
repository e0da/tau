"""Pure Sans-IO mapping between CI telemetry events and canonical journal records (#404)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any, cast

from tau.domain.ci_stats import CITelemetryEvent


def telemetry_event_to_journal_record(
    event: Mapping[str, Any],
    *,
    visibility: str = "public",
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Convert a CI telemetry event dict into a canonical `#JournalRecord`."""
    repo = str(event.get("repo") or "")
    run_id = str(event.get("run_id") or "")
    job = str(event.get("job") or "")
    timestamp = observed_at or str(event.get("timestamp") or event.get("observed_at") or "")
    canonical = json.dumps(dict(event), sort_keys=True, separators=(",", ":")).encode("utf-8")
    content_hash = hashlib.sha256(canonical).hexdigest()
    return {
        "schema_version": "1.0.0",
        "journal_seq": 1,
        "record_id": f"jrec_ci_{content_hash[:24]}",
        "subject": {
            "visibility": visibility,
            "repo": repo,
            "kind": "ci_job",
            "external_id": f"{run_id}:{job}",
        },
        "content_hash": content_hash,
        "source_updated_at": timestamp,
        "observed_at": timestamp,
        "payload": dict(event),
    }


def journal_records_to_telemetry_events(
    records: Iterable[Mapping[str, Any]],
    *,
    repo: str | None = None,
) -> list[CITelemetryEvent]:
    """Extract `CITelemetryEvent` instances from `ci_job` journal records."""
    events: list[CITelemetryEvent] = []
    for record in records:
        raw_subject = record.get("subject")
        if not isinstance(raw_subject, Mapping):
            continue
        subject = cast(Mapping[str, Any], raw_subject)
        if subject.get("kind") != "ci_job":
            continue
        if repo is not None and subject.get("repo") != repo:
            continue
        raw_payload = record.get("payload")
        if not isinstance(raw_payload, Mapping):
            continue
        payload = cast(Mapping[str, Any], raw_payload)
        events.append(
            CITelemetryEvent(
                run_id=str(payload.get("run_id") or ""),
                workflow=str(payload.get("workflow") or ""),
                job=str(payload.get("job") or ""),
                tier=str(payload.get("tier") or ""),
                outcome=str(payload.get("outcome") or ""),
                duration_ms=int(payload.get("duration_ms") or 0),
                timestamp=str(payload.get("timestamp") or record.get("observed_at") or ""),
            )
        )
    return events
