"""Tests for journal-backed PR provenance and derived flow reports (#637)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tau.adapters.journal_outbox import OutboxJournalClient
from tau.app.pr import provenance as pr_provenance_app
from tau.domain.pr_provenance import (
    PR_PROVENANCE_KIND,
    PRProvenanceRecord,
    compute_flow_report,
    journal_records_to_pr_provenance,
    pr_provenance_to_journal_record,
    render_flow_summary_markdown,
)


def test_pr_provenance_roundtrip_and_flow_report(tmp_path: Path) -> None:
    client = OutboxJournalClient(None, outbox_path=tmp_path / "outbox.jsonl")
    rec1 = PRProvenanceRecord(
        repo="e0da/tau",
        pr_number=664,
        author="maintainer",
        agent="builder-1",
        model="gemini-pro",
        head_sha="abc1234",
        base_branch="main",
        merged=True,
        cycle_time_seconds=120.0,
        rework_count=0,
        recorded_at="2026-12-20T12:00:00Z",
    )
    rec2 = PRProvenanceRecord(
        repo="e0da/tau",
        pr_number=665,
        author="maintainer",
        agent="builder-2",
        model="gemini-pro",
        head_sha="def5678",
        base_branch="main",
        merged=False,
        cycle_time_seconds=240.0,
        rework_count=2,
        recorded_at="2026-12-20T13:00:00Z",
    )

    res1 = pr_provenance_app.create(rec1, journal_client=client)
    res_dup = pr_provenance_app.create(rec1, journal_client=client)
    res2 = pr_provenance_app.create(rec2, journal_client=client)

    assert res1.status == "queued"
    assert res_dup.status == "duplicate"
    assert res2.status == "queued"

    listed = pr_provenance_app.list(repo="e0da/tau", journal_client=client)
    assert listed == (rec1, rec2)

    flow = pr_provenance_app.report(repo="e0da/tau", journal_client=client)
    assert flow.total_prs == 2
    assert flow.merged_prs == 1
    assert flow.mean_cycle_time_seconds == 180.0
    assert flow.total_rework == 2
    assert flow.by_agent == (("builder-1", 1), ("builder-2", 1))
    assert flow.by_model == (("gemini-pro", 2),)

    md = render_flow_summary_markdown(flow)
    assert "## PR Flow Report (`e0da/tau`)" in md
    assert "| Total PRs | 2 |" in md
    assert "| Merged PRs | 1 |" in md
    assert "| gemini-pro | 2 |" in md


def test_pr_provenance_empty_and_malformed_payloads() -> None:
    assert journal_records_to_pr_provenance(()) == ()
    empty_flow = compute_flow_report((), repo="e0da/tau")
    assert empty_flow.total_prs == 0
    assert empty_flow.mean_cycle_time_seconds == 0.0

    bad_entries: list[dict[str, Any]] = [
        {"subject": {"kind": PR_PROVENANCE_KIND, "visibility": "public"}, "payload": "not-a-dict"},
        {
            "subject": {"kind": PR_PROVENANCE_KIND, "visibility": "public"},
            "payload": {
                "repo": "e0da/tau",
                "pr_number": 1,
                "merged": "false",
                "cycle_time_seconds": 10.0,
            },
        },
        {
            "subject": {"kind": PR_PROVENANCE_KIND, "visibility": "public"},
            "payload": {
                "repo": "e0da/tau",
                "pr_number": 2,
                "merged": True,
                "cycle_time_seconds": float("nan"),
            },
        },
        {
            "subject": {"kind": PR_PROVENANCE_KIND, "visibility": "public"},
            "payload": {
                "repo": "e0da/tau",
                "pr_number": 3,
                "merged": True,
                "cycle_time_seconds": -5.0,
            },
        },
        {
            "subject": {"kind": PR_PROVENANCE_KIND, "visibility": "invalid"},
            "payload": {
                "repo": "e0da/tau",
                "pr_number": 4,
                "merged": True,
                "cycle_time_seconds": 10.0,
                "visibility": "invalid",
            },
        },
    ]
    assert journal_records_to_pr_provenance(bad_entries) == ()


def test_pr_provenance_folds_multi_sha_revisions_and_escapes_markdown() -> None:
    rev1 = PRProvenanceRecord(
        repo="e0da/tau",
        pr_number=700,
        author="dev",
        agent="builder-a",
        model="model-1",
        head_sha="sha1",
        base_branch="main",
        merged=False,
        cycle_time_seconds=60.0,
        rework_count=0,
        recorded_at="2026-12-20T10:00:00Z",
    )
    rev2 = PRProvenanceRecord(
        repo="e0da/tau",
        pr_number=700,
        author="dev",
        agent="builder-a|<script>`\n",
        model="model-2|<b>`",
        head_sha="sha2",
        base_branch="main",
        merged=True,
        cycle_time_seconds=180.0,
        rework_count=2,
        recorded_at="2026-12-20T12:00:00Z",
    )
    flow = compute_flow_report((rev1, rev2), repo="e0da/tau")
    assert flow.total_prs == 1
    assert flow.merged_prs == 1
    assert flow.mean_cycle_time_seconds == 180.0
    assert flow.total_rework == 2

    md = render_flow_summary_markdown(flow)
    assert "<script>" not in md
    assert "&lt;script&gt;" in md
    assert "\\|" in md
    assert "\\`" in md

    envelope = pr_provenance_to_journal_record(rev1)
    assert envelope["schema_version"] == "1.0.0"
    assert envelope["subject"]["kind"] == PR_PROVENANCE_KIND
