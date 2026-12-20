"""Tests for journal-backed PR provenance and derived flow reports (#637)."""

from __future__ import annotations

from pathlib import Path

from tau.adapters.journal_outbox import OutboxJournalClient
from tau.app.pr import provenance as pr_provenance_app
from tau.domain.pr_provenance import (
    PRProvenanceRecord,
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
