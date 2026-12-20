"""Unit tests for pure PR provenance domain (Model 0020) with 100% branch coverage."""

from __future__ import annotations

import pytest

from tau.domain.pr_provenance import (
    COMPUTE_MODALITIES,
    PrCheckRun,
    PrFixClaim,
    PrProvenanceError,
    PrReviewRecord,
    PrSnapshot,
    build_pr_snapshot,
    compute_flow_report,
    render_flow_report_markdown,
    render_pr_history_markdown,
    snapshot_from_github_payload,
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
    assert "### Per-Head Checks" in md
    assert "`sha1`: lint (failed)" in md
    assert "`sha2`: lint (passed)" in md
    assert "### Review Rounds" in md
    assert "[stale/superseded]" in md
    assert "### Fix Claims" in md
    assert "REQUEST_CHANGES" in md
    assert "`sha2` addresses `sha1`" in md
    assert "### Data Gaps / Retention Warnings" in md
    assert "- None detected." in md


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
    assert "### Review Rounds" not in md
    assert "### Fix Claims" not in md
    assert "### Data Gaps / Retention Warnings" in md
    assert "No CI check runs recorded." in md


def test_render_pr_history_markdown_unreviewed_tip_and_gc_risk() -> None:
    snap = build_pr_snapshot(
        repo="e0da/tau",
        pr_number=11,
        heads=("sha1", "sha2"),
        checks=(PrCheckRun(head="sha1", name="lint", passed=True),),
        reviews=(PrReviewRecord(head="sha1", kind="REQUEST_CHANGES", seq=1, author="alice"),),
        fix_claims=(),
        retained_heads=("sha2",),
        merged=False,
        captured_at="2026-12-20T00:00:00Z",
    )
    md = render_pr_history_markdown(snap)
    assert "**Unreviewed latest head:** `sha2`" in md
    assert "Unretained reviewed heads at GC risk: `sha1`." in md
    assert "missing `completed_at` timestamps" in md
    assert "missing `submitted_at` timestamps" in md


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

    with pytest.raises(PrProvenanceError, match="Invalid review kind"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1",),
            checks=(),
            reviews=(PrReviewRecord(head="sha1", kind="LGTM", seq=1),),  # type: ignore[arg-type]
            fix_claims=(),
            retained_heads=("sha1",),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="Review seq must be > 0"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1",),
            checks=(),
            reviews=(PrReviewRecord(head="sha1", kind="APPROVE", seq=0),),
            fix_claims=(),
            retained_heads=("sha1",),
            merged=False,
            captured_at="2026-12-20T00:00:00Z",
        )

    with pytest.raises(PrProvenanceError, match="Duplicate review seq=1"):
        build_pr_snapshot(
            repo="e0da/tau",
            pr_number=1,
            heads=("sha1",),
            checks=(),
            reviews=(
                PrReviewRecord(head="sha1", kind="COMMENTED", seq=1),
                PrReviewRecord(head="sha1", kind="APPROVE", seq=1),
            ),
            fix_claims=(),
            retained_heads=("sha1",),
            merged=False,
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


def test_compute_flow_report_rework_after_initial_approval_and_mixed_tz() -> None:
    # APPROVE -> REQUEST_CHANGES -> APPROVE -> merge with mixed naive/aware ISO strings
    snap = build_pr_snapshot(
        repo="e0da/tau",
        pr_number=700,
        heads=("sha1", "sha2", "sha3"),
        checks=(
            # Retried check on sha1: failed then passed -> sha1 counts as green at 00:15
            PrCheckRun(head="sha1", name="lint", passed=False, completed_at="2026-12-20T00:05:00"),
            PrCheckRun(head="sha1", name="lint", passed=True, completed_at="2026-12-20T00:15:00Z"),
        ),
        reviews=(
            PrReviewRecord(head="sha1", kind="APPROVE", seq=1, submitted_at="2026-12-20T00:20:00"),
            PrReviewRecord(
                head="sha2", kind="REQUEST_CHANGES", seq=2, submitted_at="2026-12-20T00:30:00Z"
            ),
            PrReviewRecord(head="sha3", kind="APPROVE", seq=3, submitted_at="2026-12-20T02:20:00Z"),
        ),
        fix_claims=(),
        retained_heads=("sha1", "sha2", "sha3"),
        merged=True,
        captured_at="2026-12-20T02:25:00Z",
        opened_at="2026-12-20T00:00:00",
        merged_at="2026-12-20T02:30:00Z",
    )
    report = compute_flow_report([snap])
    by_stage = {s.stage: s for s in report.stages}
    # open(00:00) -> first_green(00:15) = 900s
    assert by_stage["open -> first_green"].median_seconds == 900.0
    # first_review(00:20) -> final approval(02:20) = 7200s
    assert by_stage["first_review -> approval"].median_seconds == 7200.0
    # final approval(02:20) -> merge(02:30) = 600s
    assert by_stage["approval -> merge"].median_seconds == 600.0
    assert report.bottleneck_stage == "first_review -> approval"


def test_first_green_at_requires_timestamps_on_all_passing_checks() -> None:
    snap = build_pr_snapshot(
        repo="e0da/tau",
        pr_number=701,
        heads=("sha1",),
        checks=(
            PrCheckRun(head="sha1", name="lint", passed=True, completed_at="2026-12-20T00:05:00Z"),
            PrCheckRun(head="sha1", name="test", passed=True, completed_at=None),
        ),
        reviews=(),
        fix_claims=(),
        retained_heads=(),
        merged=False,
        captured_at="2026-12-20T00:10:00Z",
        opened_at="2026-12-20T00:00:00Z",
    )
    report = compute_flow_report([snap])
    by_stage = {s.stage: s for s in report.stages}
    assert by_stage["open -> first_green"].sample_count == 0


def test_compute_modalities_cue_parity() -> None:
    import re
    import subprocess
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        ["cue", "def", "./schemas", "-e", "#ComputeModality"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    cue_modalities = frozenset(re.findall(r'"([^"]+)"', result.stdout))
    assert cue_modalities == COMPUTE_MODALITIES


def test_cli_pr_provenance_guards_and_immutability(
    tmp_path: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    import json
    from pathlib import Path

    from tau.entrypoints.cli import main

    base = Path(str(tmp_path))
    snap = _sample_snapshot()
    raw_in = base / "input.json"
    raw_in.write_text(json.dumps(snap.to_dict()), encoding="utf-8")
    out_file = base / "snaps" / "pr637.json"

    # Missing --from-snapshot fails loudly
    with pytest.raises(SystemExit) as exc:
        main(["pr", "history", "e0da/tau", "637"])
    assert exc.value.code == 1
    assert "ERROR:" in capsys.readouterr().err

    # Missing --from-json fails loudly
    with pytest.raises(SystemExit) as exc:
        main(["pr", "snapshot", "e0da/tau", "637", "--out", str(out_file)])
    assert exc.value.code == 1
    assert "ERROR:" in capsys.readouterr().err

    # Mismatched repo or pr_number fails loudly
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "snapshot",
                "other/repo",
                "637",
                "--from-json",
                str(raw_in),
                "--out",
                str(out_file),
            ]
        )
    assert exc.value.code == 1
    assert "does not match" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "snapshot",
                "e0da/tau",
                "999",
                "--from-json",
                str(raw_in),
                "--out",
                str(out_file),
            ]
        )
    assert exc.value.code == 1
    assert "does not match" in capsys.readouterr().err

    # First write succeeds; identical second write is idempotent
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
    capsys.readouterr()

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
    capsys.readouterr()

    # Overwriting with different content is refused
    modified = snap.to_dict()
    modified["captured_at"] = "2026-12-20T09:00:00Z"
    raw_in2 = base / "input2.json"
    raw_in2.write_text(json.dumps(modified), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "snapshot",
                "e0da/tau",
                "637",
                "--from-json",
                str(raw_in2),
                "--out",
                str(out_file),
            ]
        )
    assert exc.value.code == 1
    assert "Immutable snapshot already exists" in capsys.readouterr().err

    # Missing --snapshots-dir fails loudly
    with pytest.raises(SystemExit) as exc:
        main(["flow", "report", "--snapshots-dir", str(base / "does-not-exist")])
    assert exc.value.code == 1
    assert "ERROR:" in capsys.readouterr().err


def test_cli_issue_create_modality_validation(
    tmp_path: pytest.TempPathFactory,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path

    from tau.composition import actions
    from tau.contracts.forge import IssueSnapshot
    from tau.entrypoints.cli import main

    body_file = Path(str(tmp_path)) / "body.md"
    body_file.write_text(
        "As a **maintainer**, I can **track misses**, so that **regressions stop**.\n",
        encoding="utf-8",
    )

    called: dict[str, object] = {}

    def _fake_issue_create(
        repository: str,
        kind: str,
        title: str,
        body: str,
        *,
        modality_shift: tuple[str, str] | None = None,
    ) -> IssueSnapshot:
        called["modality_shift"] = modality_shift
        return IssueSnapshot(
            number=42,
            url="https://github.com/e0da/tau/issues/42",
            labels=(kind,),
            body=body,
        )

    monkeypatch.setattr(actions, "issue_create", _fake_issue_create)

    # Valid miss with both modalities
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "create",
                "e0da/tau",
                "--kind",
                "miss",
                "--title",
                "Valid miss",
                "--body-file",
                str(body_file),
                "--failed-modality",
                "human",
                "--target-modality",
                "deterministic",
            ]
        )
    assert exc.value.code == 0
    assert called["modality_shift"] == ("human", "deterministic")
    capsys.readouterr()

    # Partial flag rejected
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "create",
                "e0da/tau",
                "--kind",
                "miss",
                "--title",
                "Partial",
                "--body-file",
                str(body_file),
                "--failed-modality",
                "human",
            ]
        )
    assert exc.value.code == 1
    assert "must be provided together" in capsys.readouterr().err

    # Invalid modality rejected
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "create",
                "e0da/tau",
                "--kind",
                "miss",
                "--title",
                "Invalid",
                "--body-file",
                str(body_file),
                "--failed-modality",
                "magic",
                "--target-modality",
                "deterministic",
            ]
        )
    assert exc.value.code == 1
    assert "Invalid --failed-modality" in capsys.readouterr().err

    # Non-miss kind rejected
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "issue",
                "create",
                "e0da/tau",
                "--kind",
                "bug",
                "--title",
                "Wrong kind",
                "--body-file",
                str(body_file),
                "--failed-modality",
                "human",
                "--target-modality",
                "deterministic",
            ]
        )
    assert exc.value.code == 1
    assert "only valid for --kind miss" in capsys.readouterr().err


def _sample_github_bundle() -> dict[str, object]:
    return {
        "repo": "e0da/tau",
        "pr": {
            "number": 637,
            "merged": False,
            "created_at": "2026-12-20T00:00:00Z",
            "updated_at": "2026-12-20T02:00:00Z",
            "merged_at": None,
            "head": {"sha": "bbbbbbb2222222"},
        },
        "commits": [
            {"sha": "aaaaaaa1111111"},
            {"sha": "bbbbbbb2222222"},
        ],
        "reviews": [
            {
                "state": "APPROVED",
                "commit_id": "bbbbbbb2222222",
                "submitted_at": "2026-12-20T01:30:00Z",
                "user": {"login": "bob"},
            },
            {
                "state": "PENDING",
                "commit_id": "bbbbbbb2222222",
                "submitted_at": "2026-12-20T01:35:00Z",
                "user": {"login": "carol"},
            },
            {
                "state": "CHANGES_REQUESTED",
                "commit_id": "aaaaaaa1111111",
                "submitted_at": "2026-12-20T00:30:00Z",
                "user": {"login": "alice"},
            },
            {
                "state": "DISMISSED",
                "commit_id": "aaaaaaa1111111",
                "submitted_at": "2026-12-20T00:45:00Z",
                "user": {"login": "alice"},
            },
            {
                "state": "COMMENTED",
                "commit_id": "bbbbbbb2222222",
                "submitted_at": "2026-12-20T01:40:00Z",
                "user": {"login": "dave"},
            },
        ],
        "check_runs": [
            {
                "head_sha": "aaaaaaa1111111",
                "name": "lint",
                "conclusion": "failure",
                "completed_at": "2026-12-20T00:05:00Z",
            },
            {
                "head_sha": "bbbbbbb2222222",
                "name": "lint",
                "conclusion": "success",
                "completed_at": "2026-12-20T01:05:00Z",
            },
            {
                "head_sha": "bbbbbbb2222222",
                "name": "in-progress-job",
                "conclusion": None,
                "completed_at": None,
            },
        ],
        "comments": [
            {
                "body": "Addressed review feedback in bbbbbbb2222222.",
                "created_at": "2026-12-20T01:10:00Z",
            }
        ],
    }


def test_snapshot_from_github_payload_normalization() -> None:
    bundle = _sample_github_bundle()
    snap = snapshot_from_github_payload(
        repo="e0da/tau",
        pr=bundle["pr"],  # type: ignore[arg-type]
        reviews=bundle["reviews"],  # type: ignore[arg-type]
        check_runs=bundle["check_runs"],  # type: ignore[arg-type]
        commits=bundle["commits"],  # type: ignore[arg-type]
        comments=bundle["comments"],  # type: ignore[arg-type]
    )
    assert snap.repo == "e0da/tau"
    assert snap.pr_number == 637
    assert snap.heads == ("aaaaaaa1111111", "bbbbbbb2222222")
    assert snap.retained_heads == frozenset({"aaaaaaa1111111", "bbbbbbb2222222"})
    assert [(r.seq, r.kind, r.head, r.author) for r in snap.reviews] == [
        (1, "REQUEST_CHANGES", "aaaaaaa1111111", "alice"),
        (2, "APPROVE", "bbbbbbb2222222", "bob"),
        (3, "COMMENTED", "bbbbbbb2222222", "dave"),
    ]
    assert [(c.head, c.name, c.passed) for c in snap.checks] == [
        ("aaaaaaa1111111", "lint", False),
        ("bbbbbbb2222222", "lint", True),
    ]
    assert snap.fix_claims == (
        PrFixClaim(
            target_head="aaaaaaa1111111",
            claim_head="bbbbbbb2222222",
            created_at="2026-12-20T01:10:00Z",
        ),
    )


def test_snapshot_from_github_payload_force_pushed_unretained_head() -> None:
    # Reviewed commit 1111111 is no longer in current commits after force-push.
    snap = snapshot_from_github_payload(
        repo="e0da/tau",
        pr={
            "number": 642,
            "merged": False,
            "created_at": "2026-12-20T00:00:00Z",
            "updated_at": "2026-12-20T01:00:00Z",
            "head": {"sha": "2222222aaaaaaa"},
        },
        reviews=[
            {
                "state": "CHANGES_REQUESTED",
                "commit_id": "1111111aaaaaaa",
                "submitted_at": "2026-12-20T00:20:00Z",
                "user": {"login": "alice"},
            }
        ],
        check_runs=[],
        commits=[],
    )
    assert snap.heads == ("1111111aaaaaaa", "2222222aaaaaaa")
    assert snap.retained_heads == frozenset({"2222222aaaaaaa"})
    assert snap.reviewed_heads == frozenset({"1111111aaaaaaa"})
    md = render_pr_history_markdown(snap)
    assert "Unretained reviewed heads at GC risk: `1111111aaaaaaa`." in md
    assert "**Unreviewed latest head:** `2222222aaaaaaa`" in md


def test_malformed_snapshot_and_github_payload_raise_provenance_error() -> None:
    with pytest.raises(PrProvenanceError, match="Malformed PR snapshot payload"):
        PrSnapshot.from_dict({"repo": "e0da/tau"})

    with pytest.raises(PrProvenanceError, match="Malformed PR snapshot payload"):
        PrSnapshot.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]

    with pytest.raises(PrProvenanceError, match="Malformed GitHub PR payload"):
        snapshot_from_github_payload(repo="e0da/tau", pr={}, reviews=[], check_runs=[])


def test_cli_github_json_and_summary_file(
    tmp_path: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    import json
    from pathlib import Path

    from tau.entrypoints.cli import main

    base = Path(str(tmp_path))
    bundle_path = base / "github-bundle.json"
    bundle_path.write_text(json.dumps(_sample_github_bundle()), encoding="utf-8")
    summary_path = base / "step-summary.md"
    out_snap = base / "frozen.json"

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "history",
                "e0da/tau",
                "637",
                "--from-github-json",
                str(bundle_path),
                "--summary-file",
                str(summary_path),
            ]
        )
    assert exc.value.code == 0
    stdout = capsys.readouterr().out
    assert "## PR Provenance: e0da/tau#637" in stdout
    summary_text = summary_path.read_text(encoding="utf-8")
    assert summary_text == stdout
    assert summary_text.endswith("\n")

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "snapshot",
                "e0da/tau",
                "637",
                "--from-github-json",
                str(bundle_path),
                "--out",
                str(out_snap),
                "--captured-at",
                "2026-12-20T02:00:00Z",
            ]
        )
    assert exc.value.code == 0
    capsys.readouterr()
    assert out_snap.is_file()

    # Conflicting flags rejected on history and snapshot
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "history",
                "--from-snapshot",
                str(out_snap),
                "--from-github-json",
                str(bundle_path),
            ]
        )
    assert exc.value.code == 1
    assert "not both" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "pr",
                "snapshot",
                "e0da/tau",
                "637",
                "--from-json",
                str(out_snap),
                "--from-github-json",
                str(bundle_path),
                "--out",
                str(base / "other.json"),
            ]
        )
    assert exc.value.code == 1
    assert "not both" in capsys.readouterr().err


def test_pr_provenance_workflow_policy() -> None:
    import re
    from pathlib import Path

    workflow_path = (
        Path(__file__).resolve().parents[2] / ".github" / "workflows" / "pr-provenance.yml"
    )
    text = workflow_path.read_text(encoding="utf-8")

    # Read-only permissions ONLY: zero write permissions anywhere
    assert "permissions:\n  contents: read\n  pull-requests: read\n  checks: read\n" in text
    assert ": write" not in text

    # Every action `uses:` must be pinned to a full 40-char hex commit SHA
    uses_lines = re.findall(r"^\s*uses:\s*([^\s#]+)", text, flags=re.MULTILINE)
    assert len(uses_lines) >= 3
    sha_pin_re = re.compile(r"^[^@]+@[0-9a-f]{40}$")
    for ref in uses_lines:
        assert sha_pin_re.match(ref), f"Unpinned action: {ref}"

    # No `${{` expression interpolation inside `run:` shell blocks (CodeQL-safe)
    in_run_block = False
    run_indent = 0
    for line in text.splitlines():
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if re.match(r"^-?\s*run:\s*\|", stripped):
            in_run_block = True
            run_indent = indent
            continue
        if in_run_block:
            if stripped and indent <= run_indent:
                in_run_block = False
            else:
                assert "${{" not in line, f"Unsafe expression in run block: {line}"


def test_github_payload_skips_non_failing_conclusions() -> None:
    snap = snapshot_from_github_payload(
        repo="e0da/tau",
        pr={"number": 644, "head": {"sha": "abc12345"}, "merged": False},
        commits=[{"sha": "abc12345"}],
        reviews=[],
        check_runs=[
            {
                "head_sha": "abc12345",
                "name": "ci",
                "conclusion": "success",
                "completed_at": "2026-12-20T12:00:00Z",
            },
            {
                "head_sha": "abc12345",
                "name": "codeql-fork-skip",
                "conclusion": "skipped",
                "completed_at": "2026-12-20T12:00:01Z",
            },
            {
                "head_sha": "abc12345",
                "name": "advisory-note",
                "conclusion": "neutral",
                "completed_at": "2026-12-20T12:00:02Z",
            },
            {
                "head_sha": "abc12345",
                "name": "superseded",
                "conclusion": "stale",
                "completed_at": "2026-12-20T12:00:03Z",
            },
            {
                "head_sha": "abc12345",
                "name": "empty-conclusion",
                "conclusion": "",
                "completed_at": "2026-12-20T12:00:04Z",
            },
        ],
        captured_at="2026-12-20T12:05:00Z",
    )
    assert snap.failed_check_names == frozenset()
    assert len(snap.checks) == 1
    assert snap.checks[0].name == "ci"
    assert snap.checks[0].passed is True


def test_github_payload_appends_pr_head_when_missing_from_commits() -> None:
    snap = snapshot_from_github_payload(
        repo="e0da/tau",
        pr={"number": 644, "head": {"sha": "head9999"}, "merged": False},
        commits=[{"sha": "old11111"}, {"sha": "old22222"}],
        reviews=[
            {
                "commit_id": "head9999",
                "state": "APPROVED",
                "submitted_at": "2026-12-20T12:01:00Z",
                "user": {"login": "reviewer"},
            }
        ],
        check_runs=[
            {
                "head_sha": "head9999",
                "name": "ci",
                "conclusion": "success",
                "completed_at": "2026-12-20T12:00:30Z",
            }
        ],
        captured_at="2026-12-20T12:05:00Z",
    )
    assert snap.heads == ("old11111", "old22222", "head9999")
    assert snap.heads[-1] == "head9999"
    assert "head9999" in snap.retained_heads
    assert len(snap.checks) == 1
    assert snap.checks[0].head == "head9999"


def test_github_payload_sorts_undated_reviews_after_dated_reviews() -> None:
    snap = snapshot_from_github_payload(
        repo="e0da/tau",
        pr={"number": 644, "head": {"sha": "h2"}, "merged": False},
        commits=[{"sha": "h1"}, {"sha": "h2"}],
        reviews=[
            {"commit_id": "h2", "state": "COMMENTED", "submitted_at": None, "user": {"login": "a"}},
            {
                "commit_id": "h1",
                "state": "CHANGES_REQUESTED",
                "submitted_at": "2026-12-20T11:00:00Z",
                "user": {"login": "b"},
            },
        ],
        check_runs=[],
        captured_at="2026-12-20T12:05:00Z",
    )
    assert [r.kind for r in snap.reviews] == ["REQUEST_CHANGES", "COMMENTED"]
    assert [r.seq for r in snap.reviews] == [1, 2]


def test_pr_snapshot_cli_rejects_non_dict_from_json(tmp_path: object) -> None:
    from pathlib import Path as _Path

    from tau.entrypoints.cli import main as _cli_main

    base = _Path(str(tmp_path))
    bad = base / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    out = base / "out.json"
    with pytest.raises(SystemExit) as exc_info:
        _cli_main(
            [
                "pr",
                "snapshot",
                "e0da/tau",
                "644",
                "--from-json",
                str(bad),
                "--out",
                str(out),
            ]
        )
    assert exc_info.value.code == 1
