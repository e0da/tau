"""Pure Sans-IO mapping between CI telemetry events and canonical journal records (#404)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any, cast

from tau.domain.ci_stats import CITelemetryEvent

_PRIVATE_VISIBILITY_RE = re.compile(r"^private:[a-z0-9][a-z0-9_-]*$")


def is_valid_visibility(value: str | None) -> bool:
    """Return True if `value` matches `#Visibility` (`public` or `private:<scope>`)."""
    if value == "public":
        return True
    return isinstance(value, str) and bool(_PRIVATE_VISIBILITY_RE.match(value))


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


def _revision_key(
    record: Mapping[str, Any], event: CITelemetryEvent, index: int
) -> tuple[str, str, int, int]:
    source_ts = str(record.get("source_updated_at") or event.timestamp or "")
    observed_at = str(record.get("observed_at") or "")
    seq = record.get("journal_seq")
    seq_num = seq if isinstance(seq, int) else 0
    return (source_ts, observed_at, seq_num, index)


def journal_records_to_telemetry_events(
    records: Iterable[Mapping[str, Any]],
    *,
    repo: str | None = None,
) -> list[CITelemetryEvent]:
    """Extract latest-revision `CITelemetryEvent`s from `ci_job` records, sorted by timestamp."""
    latest_by_subject: dict[
        tuple[str, str], tuple[tuple[str, str, int, int], CITelemetryEvent]
    ] = {}
    for index, record in enumerate(records):
        raw_subject = record.get("subject")
        if not isinstance(raw_subject, Mapping):
            continue
        subject = cast(Mapping[str, Any], raw_subject)
        if subject.get("kind") != "ci_job":
            continue
        subject_repo = str(subject.get("repo") or "")
        if repo is not None and subject_repo != repo:
            continue
        raw_payload = record.get("payload")
        if not isinstance(raw_payload, Mapping):
            continue
        payload = cast(Mapping[str, Any], raw_payload)
        event = CITelemetryEvent(
            run_id=str(payload.get("run_id") or ""),
            workflow=str(payload.get("workflow") or ""),
            job=str(payload.get("job") or ""),
            tier=str(payload.get("tier") or ""),
            outcome=str(payload.get("outcome") or ""),
            duration_ms=int(payload.get("duration_ms") or 0),
            timestamp=str(payload.get("timestamp") or record.get("observed_at") or ""),
        )
        subject_key = (subject_repo, str(subject.get("external_id") or ""))
        rev_key = _revision_key(record, event, index)
        existing = latest_by_subject.get(subject_key)
        if existing is None or rev_key > existing[0]:
            latest_by_subject[subject_key] = (rev_key, event)
    events = [item[1] for item in latest_by_subject.values()]
    events.sort(key=lambda ev: (ev.timestamp, ev.run_id, ev.job))
    return events
