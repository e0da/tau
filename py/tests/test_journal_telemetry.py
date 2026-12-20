"""Tests for journal-backed CI telemetry mapping and app cutover (#404)."""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tau.app.ci import telemetry as ci_telemetry
from tau.contracts.journal import CaptureResult
from tau.domain.journal_telemetry import (
    journal_records_to_telemetry_events,
    telemetry_event_to_journal_record,
)
from tau.entrypoints.cli import main as cli_main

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

    def query(
        self,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        results = list(self.records)
        if kind:
            results = [r for r in results if r.get("subject", {}).get("kind") == kind]
        if subject_id:
            results = [r for r in results if r.get("subject", {}).get("external_id") == subject_id]
        if since_seq is not None:
            results = [r for r in results if int(r.get("journal_seq", 0)) > since_seq]
        if limit is not None:
            results = results[:limit]
        return tuple(results)

    def checkpoint(self, visibility: str) -> int:
        return len(self.records)


def _sample_event(
    *,
    repo: str = "e0da/tau",
    run_id: str = "12345",
    job: str = "ci",
    status: str = "success",
    duration_ms: int = 4200,
    timestamp: str = "2026-12-12T17:00:00Z",
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "timestamp": timestamp,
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
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(run_id="1", job="ci", duration_ms=1000, timestamp="2026-12-12T17:00:00Z")
        )
    )
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(run_id="2", job="ci", duration_ms=3000, timestamp="2026-12-12T17:05:00Z")
        )
    )

    summaries = ci_telemetry.list(repo="e0da/tau", limit=10, journal_client=client)
    assert len(summaries) == 1
    assert summaries[0].job == "ci"
    assert summaries[0].runs == 2
    assert summaries[0].pass_rate_pct == 100.0


def test_backfilled_old_event_does_not_displace_newer_runs() -> None:
    client = _MemoryJournalClient()
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(run_id="20", job="ci", duration_ms=2000, timestamp="2026-12-12T18:00:00Z")
        )
    )
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(run_id="21", job="ci", duration_ms=4000, timestamp="2026-12-12T19:00:00Z")
        )
    )
    # Delayed backfill arrives last in capture order, with an older observation timestamp.
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(
                run_id="10",
                job="ci",
                status="failure",
                duration_ms=9999,
                timestamp="2026-12-10T01:00:00Z",
            )
        )
    )

    summaries = ci_telemetry.list(repo="e0da/tau", limit=2, journal_client=client)
    assert len(summaries) == 1
    assert summaries[0].runs == 2
    assert summaries[0].pass_rate_pct == 100.0
    assert summaries[0].max_ms == 4000


def test_multiple_retained_revisions_collapse_to_latest_revision() -> None:
    client = _MemoryJournalClient()
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(
                run_id="42",
                job="ci",
                status="failure",
                duration_ms=5000,
                timestamp="2026-12-12T17:00:00Z",
            )
        )
    )
    # Newer revision for the same (repo, run_id:job) subject supersedes the earlier one.
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(
                run_id="42",
                job="ci",
                status="success",
                duration_ms=1500,
                timestamp="2026-12-12T17:00:00Z",
            )
        )
    )

    summaries = ci_telemetry.list(repo="e0da/tau", limit=10, journal_client=client)
    assert len(summaries) == 1
    assert summaries[0].runs == 1
    assert summaries[0].pass_rate_pct == 100.0
    assert summaries[0].max_ms == 1500


def test_delayed_older_revision_does_not_overwrite_newer_revision() -> None:
    client = _MemoryJournalClient()
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(
                run_id="42",
                job="ci",
                status="success",
                duration_ms=1500,
                timestamp="2026-12-12T17:10:00Z",
            )
        )
    )
    # Delayed older revision arrives later (higher journal_seq, older source_updated_at).
    client.capture(
        telemetry_event_to_journal_record(
            _sample_event(
                run_id="42",
                job="ci",
                status="failure",
                duration_ms=9000,
                timestamp="2026-12-12T17:00:00Z",
            )
        )
    )

    summaries = ci_telemetry.list(repo="e0da/tau", limit=10, journal_client=client)
    assert len(summaries) == 1
    assert summaries[0].runs == 1
    assert summaries[0].pass_rate_pct == 100.0
    assert summaries[0].max_ms == 1500


def test_cli_ci_telemetry_list_routes_through_journal_url(
    capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TAU_JOURNAL_TOKEN", "env-secret-token")
    record = telemetry_event_to_journal_record(
        _sample_event(run_id="77", job="ci", duration_ms=2500)
    )
    seen_auth: list[str | None] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen_auth.append(self.headers.get("Authorization"))
            body = json.dumps({"records": [record]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(SystemExit) as exc_info:
            cli_main(
                [
                    "ci",
                    "telemetry",
                    "list",
                    "--repo",
                    "e0da/tau",
                    "--limit",
                    "5",
                    "--journal-url",
                    f"http://127.0.0.1:{port}",
                ]
            )
    finally:
        server.shutdown()
        server.server_close()

    assert exc_info.value.code == 0
    assert seen_auth == ["Bearer env-secret-token"]
    out = capsys.readouterr().out
    assert "ci" in out
    assert "100.0%" in out


def test_ci_telemetry_create_requires_explicit_visibility_and_supports_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _MemoryJournalClient()

    def _fake_emit(root: Path, start_ms: int, output: Path) -> Path:
        del root, start_ms
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(_sample_event(repo="example/private-repo", run_id="88", job="ci")) + "\n",
            encoding="utf-8",
        )
        return output

    monkeypatch.setattr(ci_telemetry, "emit_telemetry_event", _fake_emit)

    with pytest.raises(ValueError, match="Explicit visibility"):
        ci_telemetry.create(tmp_path, start_ms=0, journal_client=client)
    with pytest.raises(ValueError, match="Explicit visibility"):
        ci_telemetry.create(tmp_path, start_ms=0, journal_client=client, visibility="private")
    with pytest.raises(ValueError, match="Explicit visibility"):
        ci_telemetry.create(tmp_path, start_ms=0, journal_client=client, visibility="private:-bad")

    assert client.records == []

    ci_telemetry.create(tmp_path, start_ms=0, journal_client=client, visibility="private:team_ops")
    assert len(client.records) == 1
    assert client.records[0]["subject"]["visibility"] == "private:team_ops"
    assert client.records[0]["subject"]["repo"] == "example/private-repo"

    record_file = tmp_path / "private-telemetry-record.json"
    record_file.write_text(json.dumps(client.records[0]), encoding="utf-8")
    vet = subprocess.run(
        ["cue", "vet", "schemas/journal.cue", str(record_file), "-d", "#JournalRecord"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert vet.returncode == 0, vet.stdout + vet.stderr
