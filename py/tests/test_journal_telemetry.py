"""Tests for journal-backed CI telemetry mapping and app cutover (#404)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from tau.app.ci import telemetry as ci_telemetry
from tau.contracts.journal import CaptureResult
from tau.domain.journal_telemetry import (
    journal_records_to_telemetry_events,
    telemetry_event_to_journal_record,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]


class _MemoryJournalClient:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def health(self) -> bool:
        return True

    def capture(self, record: dict[str, Any]) -> CaptureResult:
        seq = len(self.records) + 1
        self.records.append({**record, "journal_seq": seq})
        return CaptureResult(status="captured", journal_seq=seq)

    def query(self) -> tuple[dict[str, Any], ...]:
        return tuple(self.records)

    def checkpoint(self, visibility: str) -> int:
        return len(self.records)


def _sample_event(
    *,
    repo: str = "e0da/tau",
    run_id: str = "12345",
    job: str = "ci",
    status: str = "success",
    duration_ms: int = 4200,
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "timestamp": "2026-12-12T17:00:00Z",
        "repo": repo,
        "workflow": "CI",
        "job": job,
        "tier": "check",
        "run_id": run_id,
        "outcome": status,
        "duration_ms": duration_ms,
    }


def test_telemetry_event_maps_to_valid_cue_journal_record(tmp_path: Path) -> None:
    event = _sample_event()
    record = telemetry_event_to_journal_record(event, visibility="public")

    assert record["subject"] == {
        "visibility": "public",
        "repo": "e0da/tau",
        "kind": "ci_job",
        "external_id": "12345:ci",
    }
    assert record["record_id"].startswith("jrec_ci_")
    assert len(record["content_hash"]) == 64

    record_file = tmp_path / "telemetry-record.json"
    record_file.write_text(json.dumps(record), encoding="utf-8")
    vet = subprocess.run(
        ["cue", "vet", "schemas/journal.cue", str(record_file), "-d", "#JournalRecord"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert vet.returncode == 0, vet.stdout + vet.stderr


def test_journal_records_filter_to_ci_job_and_repo() -> None:
    tau_rec = telemetry_event_to_journal_record(_sample_event(repo="e0da/tau", job="ci"))
    other_rec = telemetry_event_to_journal_record(_sample_event(repo="example/other", job="ci"))
    issue_rec: dict[str, Any] = {
        "subject": {
            "visibility": "public",
            "repo": "e0da/tau",
            "kind": "issue",
            "external_id": "1",
        },
        "payload": {"title": "not telemetry"},
    }
    bad_payload_rec: dict[str, Any] = {
        "subject": {
            "visibility": "public",
            "repo": "e0da/tau",
            "kind": "ci_job",
            "external_id": "2",
        },
        "payload": "not-a-mapping",
    }

    extracted = journal_records_to_telemetry_events(
        [tau_rec, other_rec, issue_rec, bad_payload_rec], repo="e0da/tau"
    )
    assert len(extracted) == 1
    assert extracted[0].job == "ci"
    assert extracted[0].outcome == "success"


def test_ci_telemetry_list_reads_from_journal_client() -> None:
    client = _MemoryJournalClient()
    client.capture(telemetry_event_to_journal_record(_sample_event(job="ci", duration_ms=1000)))
    client.capture(telemetry_event_to_journal_record(_sample_event(job="ci", duration_ms=3000)))

    summaries = ci_telemetry.list(repo="e0da/tau", limit=10, journal_client=client)
    assert len(summaries) == 1
    assert summaries[0].job == "ci"
    assert summaries[0].runs == 2
    assert summaries[0].pass_rate_pct == 100.0
