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
        ("refuse-conditional-only-human-quorum.cue", "_has_human_quorum"),
        (
            "refuse-cross-boundary-review-group.cue",
            'conflicting values "boundary.primary" and "boundary.external_advisory"',
        ),
        (
            "refuse-rollout-without-stage1-control-plane.cue",
            "_has_stage1_control_plane",
        ),
        (
            "refuse-rollout-stable-without-attestation.cue",
            "conflicting values true and false",
        ),
        (
            "refuse-rollout-cross-boundary-target.cue",
            'conflicting values "boundary.primary" and "boundary.external_advisory"',
        ),
        (
            "refuse-rollout-control-plane-after-stage1.cue",
            "conflicting values 1 and 2",
        ),
        (
            "refuse-ci-pool-cross-boundary-worker.cue",
            'conflicting values "boundary.primary" and "boundary.external_advisory"',
        ),
        (
            "refuse-ci-pool-non-distinct-principal.cue",
            "not_reviewer",
        ),
        (
            "refuse-ci-pool-priority-gap.cue",
            "_priority_contiguity",
        ),
        (
            "refuse-ci-pool-public-fork-execution.cue",
            'conflicting values "private" and "public"',
        ),
        (
            "refuse-ci-pool-principal-missing-post-ci-check.cue",
            "can_post",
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


@pytest.mark.parametrize(
    ("case_name", "overlay_cue", "expected_stderr"),
    [
        (
            "empty_path_globs",
            """package schemas
system_model: review_policies: "review_policy.empty_globs": {
    description: "Empty path_globs list must be rejected"
    trust_boundary: "boundary.primary"
    draft_to_ready: {
        quorums: [{group: "group.tier_1", min_approvals: 1, path_globs: []}]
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
            "path_globs",
        ),
        (
            "exclude_author_false",
            """package schemas
system_model: review_policies: "review_policy.self_approve": {
    description: "Disabling exclude_author must be rejected"
    trust_boundary: "boundary.primary"
    draft_to_ready: {
        quorums: [{group: "group.tier_1", min_approvals: 1, exclude_author: false}]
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
            "exclude_author",
        ),
        (
            "duplicate_group_in_draft_to_ready",
            """package schemas
system_model: review_policies: "review_policy.dup_draft": {
    description: "Duplicate group in draft_to_ready.quorums"
    trust_boundary: "boundary.primary"
    draft_to_ready: {
        quorums: [
            {group: "group.tier_1", min_approvals: 1},
            {group: "group.tier_1", min_approvals: 1},
        ]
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
            "_draft_quorum_groups",
        ),
        (
            "duplicate_group_in_ready_to_merge",
            """package schemas
system_model: review_policies: "review_policy.dup_merge": {
    description: "Duplicate group in ready_to_merge.quorums"
    trust_boundary: "boundary.primary"
    draft_to_ready: {
        quorums: [{group: "group.tier_1", min_approvals: 1}]
        require_ci_green: true
        require_zero_unresolved_threads: true
        require_zero_changes_requested: true
    }
    ready_to_merge: {
        require_draft_to_ready: true
        quorums: [
            {group: "group.tier_2", min_approvals: 1},
            {group: "group.tier_2", min_approvals: 1},
        ]
        stacked_merge_method: "merge"
        standalone_merge_method: "squash"
    }
}
""",
            "_merge_quorum_groups",
        ),
        (
            "unsatisfiable_overlapping_merge_disjoint",
            """package schemas
system_model: review_groups: "group.security_overlap": {
    description: "Security group sharing the sole human_sovereign principal"
    trust_boundary: "boundary.primary"
    member_kind: "human_sovereign"
    members: ["principal.human_sovereign"]
}
system_model: review_policies: "review_policy.overlap_merge": {
    description: "Two overlapping allow_overlap: false quorums exceed distinct members"
    trust_boundary: "boundary.primary"
    draft_to_ready: {
        quorums: [{group: "group.tier_1", min_approvals: 1}]
        require_ci_green: true
        require_zero_unresolved_threads: true
        require_zero_changes_requested: true
    }
    ready_to_merge: {
        require_draft_to_ready: true
        quorums: [
            {group: "group.tier_2", min_approvals: 1, allow_overlap: false},
            {group: "group.security_overlap", min_approvals: 1, allow_overlap: false},
        ]
        stacked_merge_method: "merge"
        standalone_merge_method: "squash"
    }
}
""",
            "_merge_disjoint_satisfiable",
        ),
        (
            "unsatisfiable_cross_stage_disjoint",
            """package schemas
system_model: review_groups: "group.mixed_overlap": {
    description: "Mixed group sharing both tier_1 and tier_2 sole members"
    trust_boundary: "boundary.primary"
    member_kind: "any"
    members: ["principal.reviewer_app", "principal.human_sovereign"]
}
system_model: review_policies: "review_policy.overlap_combined": {
    description: "Combined draft+merge allow_overlap: false slots exceed distinct union"
    trust_boundary: "boundary.primary"
    draft_to_ready: {
        quorums: [{group: "group.tier_1", min_approvals: 1, allow_overlap: false}]
        require_ci_green: true
        require_zero_unresolved_threads: true
        require_zero_changes_requested: true
    }
    ready_to_merge: {
        require_draft_to_ready: true
        quorums: [
            {group: "group.tier_2", min_approvals: 1, allow_overlap: false},
            {group: "group.mixed_overlap", min_approvals: 1, allow_overlap: false},
        ]
        stacked_merge_method: "merge"
        standalone_merge_method: "squash"
    }
}
""",
            "_combined_disjoint_satisfiable",
        ),
    ],
)
def test_review_policy_rejects_quorum_hardening_violations(
    tmp_path: Path,
    case_name: str,
    overlay_cue: str,
    expected_stderr: str,
) -> None:
    overlay = tmp_path / f"{case_name}.cue"
    overlay.write_text(overlay_cue, encoding="utf-8")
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
    assert proc.returncode != 0, f"expected {case_name} to fail cue vet"
    assert expected_stderr in proc.stderr, (
        f"expected {expected_stderr!r} in stderr for {case_name}, got:\n{proc.stderr}"
    )


@pytest.mark.parametrize(
    ("case_name", "overlay_cue", "expected_stderr"),
    [
        (
            "empty_rollout_targets",
            """package schemas
system_model: rollout_policies: "rollout_policy.empty": {
    description: "Rollout policy with zero targets"
    trust_boundary: "boundary.primary"
    require_monotonic_semver: true
    auto_rollback_on_failure: true
    quarantine_failed_release: true
    require_prior_stage_healthy: true
    targets: {}
}
""",
            "_has_targets",
        ),
        (
            "fleet_host_at_stage_1",
            """package schemas
system_model: rollout_policies: "rollout_policy.fleet_stage1": {
    description: "Fleet host erroneously placed in stage 1"
    trust_boundary: "boundary.primary"
    require_monotonic_semver: true
    auto_rollback_on_failure: true
    quarantine_failed_release: true
    require_prior_stage_healthy: true
    targets: {
        "target.cp_ok": {
            description: "Valid stage-1 control plane"
            kind: "control_plane"
            stage: 1
            channel: "stable"
            artifact_kind: "container_image"
            trust_boundary: "boundary.primary"
            require_attestation: true
            health_probe: "http_ready_ok"
        }
        "target.fleet_bad": {
            description: "Fleet host placed at stage 1"
            kind: "fleet_host"
            stage: 1
            channel: "stable"
            artifact_kind: "cli_bundle"
            trust_boundary: "boundary.primary"
            require_attestation: true
            health_probe: "cli_ok"
        }
    }
}
""",
            "invalid value 1 (out of bound >=2)",
        ),
        (
            "disable_auto_rollback_rejected",
            """package schemas
system_model: rollout_policies: "rollout_policy.no_rollback": {
    description: "Rollout policy disabling automatic rollback"
    trust_boundary: "boundary.primary"
    require_monotonic_semver: true
    auto_rollback_on_failure: false
    quarantine_failed_release: true
    require_prior_stage_healthy: true
    targets: {
        "target.cp_ok": {
            description: "Valid stage-1 control plane"
            kind: "control_plane"
            stage: 1
            channel: "stable"
            artifact_kind: "container_image"
            trust_boundary: "boundary.primary"
            require_attestation: true
            health_probe: "http_ready_ok"
        }
    }
}
""",
            "conflicting values true and false",
        ),
        (
            "stage_gap_rejected",
            """package schemas
system_model: rollout_policies: "rollout_policy.stage_gap": {
    description: "Rollout policy skipping stage 2 between stage 1 and stage 3"
    trust_boundary: "boundary.primary"
    require_monotonic_semver: true
    auto_rollback_on_failure: true
    quarantine_failed_release: true
    require_prior_stage_healthy: true
    targets: {
        "target.cp_ok": {
            description: "Valid stage-1 control plane"
            kind: "control_plane"
            stage: 1
            channel: "stable"
            artifact_kind: "container_image"
            trust_boundary: "boundary.primary"
            require_attestation: true
            health_probe: "http_ready_ok"
        }
        "target.fleet_stage3": {
            description: "Fleet host at stage 3 with no stage 2 target"
            kind: "fleet_host"
            stage: 3
            channel: "stable"
            artifact_kind: "cli_bundle"
            trust_boundary: "boundary.primary"
            require_attestation: true
            health_probe: "cli_ok"
        }
    }
}
""",
            "_stage_contiguity",
        ),
    ],
)
def test_rollout_policy_rejects_hardening_violations(
    tmp_path: Path,
    case_name: str,
    overlay_cue: str,
    expected_stderr: str,
) -> None:
    overlay = tmp_path / f"{case_name}.cue"
    overlay.write_text(overlay_cue, encoding="utf-8")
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
    assert proc.returncode != 0, f"expected {case_name} to fail cue vet"
    assert expected_stderr in proc.stderr, (
        f"expected {expected_stderr!r} in stderr for {case_name}, got:\n{proc.stderr}"
    )
