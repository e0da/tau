"""CUE schema vet and negative conformance tests for `schemas/system_model.cue` (#648, #772)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFORMANCE_DIR = REPO_ROOT / "schemas" / "conformance" / "system_model"


def test_system_model_schema_vets_cleanly() -> None:
    proc = subprocess.run(
        ["cue", "vet", "-c", "./schemas"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    ("fixture_name", "expected_stderr"),
    [
        ("refuse-fleet-owner-on-local-fs.cue", "backing.local_fs"),
        ("refuse-unknown-claim-subject.cue", "process.nonexistent"),
        ("refuse-multi-impl-behavior-without-conformance.cue", "multi_impl_rationale"),
        (
            "refuse-bot-in-human-review-group.cue",
            'conflicting values "human_sovereign" and "github_app"',
        ),
        ("refuse-merge-policy-without-human-group.cue", "_has_human_quorum"),
        (
            "refuse-cross-boundary-review-group.cue",
            'conflicting values "boundary.primary" and "boundary.external_advisory"',
        ),
    ],
)
def test_system_model_negative_conformance_fixtures_fail_cue_vet(
    fixture_name: str,
    expected_stderr: str,
) -> None:
    fixture = CONFORMANCE_DIR / fixture_name
    assert fixture.is_file(), f"missing fixture: {fixture}"
    proc = subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            "schemas/policy_algebra.cue",
            "schemas/system_model_defs.cue",
            "schemas/system_model.cue",
            str(fixture.relative_to(REPO_ROOT)),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0, f"expected {fixture_name} to fail cue vet"
    assert expected_stderr in proc.stderr, (
        f"expected {expected_stderr!r} in stderr for {fixture_name}, got:\n{proc.stderr}"
    )


def test_review_policy_rejects_unsatisfiable_quorum(tmp_path: Path) -> None:
    overlay = tmp_path / "unsatisfiable_quorum.cue"
    overlay.write_text(
        """package schemas
system_model: review_policies: "review_policy.unsatisfiable": {
    description: "Quorum exceeds group member count"
    trust_boundary: "boundary.primary"
    draft_to_ready: {
        quorums: [{group: "group.tier_1", min_approvals: 2}]
        require_ci_green: true
        require_zero_unresolved_threads: true
        require_zero_changes_requested: true
    }
    ready_to_merge: {
        require_draft_to_ready: true
        quorums: [{group: "group.tier_2", min_approvals: 1}]
        stacked_merge_method: "merge"
        standalone_merge_method: "squash"
    }
}
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            "schemas/policy_algebra.cue",
            "schemas/system_model_defs.cue",
            "schemas/system_model.cue",
            str(overlay),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0, "expected unsatisfiable quorum to fail cue vet"
    assert "satisfiable" in proc.stderr, proc.stderr
