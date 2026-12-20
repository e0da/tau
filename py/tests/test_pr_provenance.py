"""Unit tests for pure PR provenance domain (Model 0020) with 100% branch coverage."""

from __future__ import annotations

import pytest

from tau.domain.pr_provenance import (
    PrCheckRun,
    PrFixClaim,
    PrProvenanceError,
    PrReviewRecord,
    PrSnapshot,
    build_pr_snapshot,
    compute_flow_report,
    render_flow_report_markdown,
    render_pr_history_markdown,
    validate_provenance_invariants,
)


def _sample_snapshot(
    *,
    opened_at: str | None = "2026-12-20T00:00:00Z",
    green_at: str | None = "2026-12-20T00:10:00Z",
    rc_at: str | None = "2026-12-20T00:30:00Z",
    approve_at: str | None = "2026-12-20T01:30:00Z",
    merged_at: str | None = "2026-12-20T01:40:00Z",
    include_rc: bool = True,
) -> PrSnapshot:
    checks = (
        PrCheckRun(head="sha1", name="lint", passed=False, completed_at="2026-12-20T00:05:00Z"),
        PrCheckRun(head="sha2", name="lint", passed=True, completed_at=green_at),
    )
    reviews: tuple[PrReviewRecord, ...] = (
        (
            PrReviewRecord(
                head="sha1",
                kind="REQUEST_CHANGES",
                seq=1,
                submitted_at=rc_at,
                author="alice",
            ),
            PrReviewRecord(
                head="sha2",
                kind="APPROVE",
                seq=2,
                submitted_at=approve_at,
                author="bob",
            ),
        )
        if include_rc
        else (
            PrReviewRecord(
                head="sha2",
                kind="APPROVE",
                seq=1,
                submitted_at=approve_at,
            ),
        )
    )
    claims = (PrFixClaim(target_head="sha1", claim_head="sha2", created_at="2026-12-20T00:40:00Z"),)
    return build_pr_snapshot(
        repo="e0da/tau",
        pr_number=637,
        heads=("sha1", "sha2"),
        checks=checks,
        reviews=reviews,
        fix_claims=claims,
        retained_heads=("sha1", "sha2"),
        merged=True,
        captured_at="2026-12-20T01:35:00Z",
        opened_at=opened_at,
        merged_at=merged_at,
    )


def test_build_pr_snapshot_roundtrip_and_markdown() -> None:
    snap = _sample_snapshot()
    assert snap.reviewed_heads == frozenset({"sha1", "sha2"})
    assert snap.failed_check_names == frozenset({"lint"})
    assert len(snap.timeline) == 7

    raw = snap.to_dict()
    restored = PrSnapshot.from_dict(raw)
    assert restored == snap

    md = render_pr_history_markdown(snap)
    assert "## PR Provenance: e0da/tau#637" in md
    assert "**Status:** merged" in md
    assert "### Reviews" in md
    assert "### Fix Claims" in md
    assert "REQUEST_CHANGES" in md
    assert "`sha2` addresses `sha1`" in md


def test_render_pr_history_markdown_minimal_open_pr() -> None:
    snap = build_pr_snapshot(
        repo="e0da/tau",
        pr_number=10,
        heads=("sha1",),
        checks=(),
        reviews=(),
        fix_claims=(),
        retained_heads=(),
        merged=False,
        captured_at="2026-12-20T00:00:00Z",
    )
    md = render_pr_history_markdown(snap)
    assert "**Status:** open" in md
    assert "**Reviewed heads:** none" in md
    assert "**Failed checks observed:** none" in md
    assert "### Reviews" not in md
    assert "### Fix Claims" not in md


def test_invariant_validations_reject_violations() -> None:
    with pytest.raises(PrProvenanceError, match="at least one head"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=(),
            checks=(),
            reviews=(),
            fix_claims=(),
            retained_heads=(),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="Duplicate head"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1", "sha1"),
            checks=(),
            reviews=(),
            fix_claims=(),
            retained_heads=(),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="unknown head"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1",),
            checks=(PrCheckRun(head="missing", name="lint", passed=True),),
            reviews=(),
            fix_claims=(),
            retained_heads=(),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="unknown head"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1",),
            checks=(),
            reviews=(PrReviewRecord(head="missing", kind="APPROVE", seq=1),),
            fix_claims=(),
            retained_heads=(),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="inv_approve_after_request_changes"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1", "sha2"),
            checks=(),
            reviews=(
                PrReviewRecord(head="sha1", kind="REQUEST_CHANGES", seq=1),
                PrReviewRecord(head="sha1", kind="APPROVE", seq=2),
            ),
            fix_claims=(),
            retained_heads=("sha1",),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    # Approve occurring BEFORE a later REQUEST_CHANGES on same/later head is allowed by Model 0020
    snap_ok = build_pr_snapshot(
        repo="e0da/tau",
        pr_number=1,
        heads=("sha1", "sha2"),
        checks=(),
        reviews=(
            PrReviewRecord(head="sha1", kind="APPROVE", seq=1),
            PrReviewRecord(head="sha2", kind="REQUEST_CHANGES", seq=2),
        ),
        fix_claims=(),
        retained_heads=("sha1", "sha2"),
        merged=False,
        captured_at="2026-12-20T00:00:00Z",
    )
    assert len(snap_ok.reviews) == 2

    with pytest.raises(PrProvenanceError, match="unknown head"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1",),
            checks=(),
            reviews=(),
            fix_claims=(PrFixClaim(target_head="sha1", claim_head="missing"),),
            retained_heads=(),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="inv_fix_claim_cites_later_head"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1", "sha2"),
            checks=(),
            reviews=(),
            fix_claims=(PrFixClaim(target_head="sha2", claim_head="sha1"),),
            retained_heads=(),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="inv_reviewed_heads_retained"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1",),
            checks=(),
            reviews=(PrReviewRecord(head="sha1", kind="APPROVE", seq=1),),
            fix_claims=(),
            retained_heads=(),
            merged=True,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="inv_snapshot_complete_at_merge"):
        validate_provenance_invariants(
            heads=("sha1",),
            checks=(PrCheckRun(head="sha1", name="lint", passed=False),),
            reviews=(PrReviewRecord(head="sha1", kind="APPROVE", seq=1),),
            fix_claims=(),
            retained_heads=("sha1",),
            merged=True,
            snapshot_taken=True,
            snapshot_heads=("sha1",),
            snapshot_failed_checks=(),
        )


def test_compute_flow_report_identifies_bottleneck_and_rework() -> None:
    s1 = _sample_snapshot(include_rc=True)
    # s2 has no rework and negative/missing timestamps on some stages
    s2 = _sample_snapshot(
        include_rc=False,
        opened_at="2026-12-20T00:00:00Z",
        green_at=None,
        approve_at="2026-12-20T00:05:00Z",
        merged_at="2026-12-20T00:01:00Z",  # negative delta -> ignored
    )
    report = compute_flow_report([s1, s2])
    assert report.snapshot_count == 2
    assert report.total_rework_rounds == 1
    assert report.rework_rate == 0.5
    # In s1: open->green=600s, green->review=1200s, review->approval=3600s, approval->merge=600s
    assert report.bottleneck_stage == "first_review -> approval"

    md = render_flow_report_markdown(report)
    assert "## PR Flow Bottleneck Report" in md
    assert "first_review -> approval" in md
    assert "50.0%" in md


def test_compute_flow_report_empty_snapshots() -> None:
    report = compute_flow_report([])
    assert report.snapshot_count == 0
    assert report.bottleneck_stage is None
    assert report.total_rework_rounds == 0
    assert report.rework_rate == 0.0
    md = render_flow_report_markdown(report)
    assert "**Binding bottleneck stage:** none" in md


def test_cli_pr_snapshot_history_and_flow_report(
    tmp_path: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    import json
    from pathlib import Path

    from tau.entrypoints.cli import main

    base = Path(str(tmp_path))
    raw_in = base / "input.json"
    snap = _sample_snapshot()
    raw_in.write_text(json.dumps(snap.to_dict()), encoding="utf-8")

    snaps_dir = base / "snaps"
    out_file = snaps_dir / "pr637.json"

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "snapshot",
                "e0da/tau",
                "637",
                "--from-json",
                str(raw_in),
                "--out",
                str(out_file),
            ]
        )
    assert exc.value.code == 0
    assert out_file.is_file()

    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        main(["pr", "history", "--from-snapshot", str(out_file)])
    assert exc.value.code == 0
    history_out = capsys.readouterr().out
    assert "## PR Provenance: e0da/tau#637" in history_out

    with pytest.raises(SystemExit) as exc:
        main(["flow", "report", "--snapshots-dir", str(snaps_dir)])
    assert exc.value.code == 0
    flow_out = capsys.readouterr().out
    assert "## PR Flow Bottleneck Report" in flow_out
    assert "first_review -> approval" in flow_out


def test_issue_create_appends_modality_shift() -> None:
    from tau.app import issue as issue_app
    from tau.contracts.forge import IssueLabel, IssueSnapshot

    captured: dict[str, str] = {}

    class _FakeForge:
        def list_issue_labels(self, repository: str) -> list[IssueLabel]:
            return [IssueLabel(name="miss", color="d73a4a", description="")]

        def create_issue(self, repository: str, title: str, body: str, label: str) -> IssueSnapshot:
            captured["body"] = body
            return IssueSnapshot(
                number=1,
                url="https://github.com/e0da/tau/issues/1",
                labels=(label,),
                body=body,
            )

    issue_app.create(
        "e0da/tau",
        "miss",
        "Test miss",
        "As a **maintainer**, I can **track misses**, so that **regressions stop**.",
        forge=_FakeForge(),  # type: ignore[arg-type]
        modality_shift=("human", "deterministic"),
    )
    assert "Modality shift: human -> deterministic" in captured["body"]
