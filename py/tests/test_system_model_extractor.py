"""Integration & conformance tests for `RepoSystemModelExtractor` against the real `tau` repo."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tau.adapters.system_model.repo_extractor import (
    RepoSystemModelExtractor,
    _parse_ci_worker_node,  # pyright: ignore[reportPrivateUsage]
    _parse_ci_worker_pool,  # pyright: ignore[reportPrivateUsage]
    _parse_rollout_target,  # pyright: ignore[reportPrivateUsage]
)
from tau.app import model as model_app
from tau.composition import process as build_process
from tau.contracts.system_model import (
    BehaviorSpec,
    CiWorkerNodeSpec,
    CiWorkerPausePolicySpec,
    CiWorkerPoolSpec,
    RolloutTargetSpec,
    SystemModel,
)
from tau.entrypoints.cli import main as cli_main
from tau.testing.conformance.system_model import check_system_model_conformance
from tau.testing.fakes.system_model import FakeSystemModelPort

REPO_ROOT = Path(__file__).resolve().parents[2]
SYSTEM_MODEL_CUE = REPO_ROOT / "schemas" / "system_model.cue"


def test_fake_system_model_conformance() -> None:
    check_system_model_conformance(FakeSystemModelPort)


def test_repo_extractor_conformance() -> None:
    check_system_model_conformance(lambda: RepoSystemModelExtractor(process=build_process()))


def test_real_repo_reflexion_drift_is_zero() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    report = model_app.drift(repo_root=REPO_ROOT, system_model=port)

    assert report.divergences == (), f"unexpected divergences: {report.divergences}"
    assert report.absences == (), f"unexpected absences: {report.absences}"


def test_system_model_loads_principal_authority_entities() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    model = port.load_model(repo_root=REPO_ROOT)

    assert "boundary.primary" in model.trust_boundaries
    assert "boundary.external_advisory" in model.trust_boundaries
    assert "principal.human_sovereign" in model.principals
    assert "principal.integrator_app" in model.principals
    assert "principal.reviewer_app" in model.principals
    assert "repo_binding.primary_managed" in model.repo_authority_bindings
    assert "store.github_app_vault" in model.stores
    assert model.stores["store.github_app_vault"].hosted_by == "backing.host_vault"
    assert "group.tier_1" in model.review_groups
    assert model.review_groups["group.tier_1"].member_kind == "github_app"
    assert "group.tier_2" in model.review_groups
    assert model.review_groups["group.tier_2"].member_kind == "human_sovereign"
    assert "review_policy.default_managed" in model.review_policies
    default_policy = model.review_policies["review_policy.default_managed"]
    assert default_policy.draft_to_ready.quorums[0].group == "group.tier_1"
    assert default_policy.draft_to_ready.quorums[0].exclude_author is True
    assert default_policy.ready_to_merge.quorums[0].group == "group.tier_2"
    assert default_policy.ready_to_merge.quorums[0].allow_overlap is False
    assert "store.rollout_state" in model.stores
    assert model.stores["store.rollout_state"].hosted_by == "backing.postgres"
    assert "behavior.release_rollout_reconciliation" in model.behaviors
    assert "claim.release_rollout_safety" in model.claims
    assert "rollout_policy.default_managed" in model.rollout_policies
    rollout = model.rollout_policies["rollout_policy.default_managed"]
    assert rollout.require_monotonic_semver is True
    assert rollout.auto_rollback_on_failure is True
    assert rollout.quarantine_failed_release is True
    assert rollout.require_prior_stage_healthy is True
    assert rollout.targets["target.control_plane_journal"].stage == 1
    assert rollout.targets["target.fleet_workstation_cli"].stage == 2
    assert rollout.targets["target.downstream_overlay_pin"].stage == 3


@pytest.mark.parametrize(
    ("case_name", "overlay_cue", "expected_stderr"),
    [
        (
            "github_app_approve_pr",
            """
package schemas
system_model: principals: "principal.bad_reviewer": {
    kind: "github_app"
    trust_boundary: "boundary.primary"
    capabilities: ["approve_pr", "read_repo"]
    description: "Invalid app holding approve_pr"
}
""",
            "approve_pr",
        ),
        (
            "github_app_bypass_protect_main",
            """
package schemas
system_model: principals: "principal.bad_bypass": {
    kind: "github_app"
    trust_boundary: "boundary.primary"
    capabilities: ["bypass_protect_main"]
    description: "Invalid app holding bypass_protect_main"
}
""",
            "bypass_protect_main",
        ),
        (
            "cross_boundary_review_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.cross_review": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.integrator_app"
    review_principal: "principal.external_advisory_agent"
    approver_principal: "principal.human_sovereign"
    authority_profile: "three_principal"
}
""",
            "conflicting values",
        ),
        (
            "cross_boundary_author_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.cross_author": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.external_advisory_agent"
    approver_principal: "principal.human_sovereign"
    authority_profile: "three_principal"
}
""",
            "conflicting values",
        ),
        (
            "github_app_as_approver_in_three_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.bad_approver": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.integrator_app"
    review_principal: "principal.reviewer_app"
    approver_principal: "principal.reviewer_app"
    authority_profile: "three_principal"
}
""",
            "human_sovereign",
        ),
        (
            "author_equals_review_principal",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.same_author_review": {
    trust_boundary: "boundary.primary"
    author_principal: "principal.integrator_app"
    review_principal: "principal.integrator_app"
    approver_principal: "principal.human_sovereign"
    authority_profile: "three_principal"
}
""",
            "_distinct_author_reviewer",
        ),
        (
            "authority_profile_mismatch_with_trust_boundary",
            """
package schemas
system_model: repo_authority_bindings: "repo_binding.profile_mismatch": {
    trust_boundary: "boundary.primary"
    authority_profile: "advisory"
}
""",
            "conflicting values",
        ),
        (
            "vault_on_local_fs",
            """
package schemas
system_model: stores: "store.bad_github_app_vault": {
    role: "owner"
    scope: "fleet"
    hosted_by: "backing.local_fs"
    owner_process: "process.tau_server"
    bound_to: ["ex/lib/tau/adapters/github_app/vault.ex"]
    intent_owner: "maintainer"
}
""",
            "backing.local_fs",
        ),
    ],
)
def test_cue_vet_rejects_authority_and_placement_violations(
    tmp_path: Path,
    case_name: str,
    overlay_cue: str,
    expected_stderr: str,
) -> None:
    overlay_path = tmp_path / f"{case_name}.cue"
    overlay_path.write_text(overlay_cue, encoding="utf-8")
    result = subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            str(REPO_ROOT / "schemas" / "policy_algebra.cue"),
            str(REPO_ROOT / "schemas" / "system_model_defs.cue"),
            str(SYSTEM_MODEL_CUE),
            str(overlay_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0, f"expected CUE vet failure for {case_name}"
    assert expected_stderr in result.stderr, (
        f"expected {expected_stderr!r} in stderr for {case_name}, got:\n{result.stderr}"
    )


def test_system_model_loads_seeded_behaviors() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    model = port.load_model(repo_root=REPO_ROOT)

    assert "behavior.reflexion_drift_check" in model.behaviors
    assert "behavior.journal_outbox_delivery" in model.behaviors
    multi = model.behaviors["behavior.journal_outbox_delivery"]
    assert len(multi.implemented_by) == 2
    assert multi.multi_impl_rationale is not None
    assert multi.conformance_suite is not None


def test_cli_model_trace_hit_and_blind_spot(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_hit:
        cli_main(["model", "explain", "py/tau/domain/system_model.py", "--json"])
    assert exc_hit.value.code == 0
    hit_payload = json.loads(capsys.readouterr().out)
    assert "behavior.reflexion_drift_check" in hit_payload["behaviors"]
    assert "claim.single_owner_placement" in hit_payload["claims"]
    assert hit_payload["blind_spots"] == []

    with pytest.raises(SystemExit) as exc_miss:
        cli_main(["model", "explain", "py/tau/domain/nonexistent_module.py"])
    assert exc_miss.value.code == 0
    miss_out = capsys.readouterr().out
    assert "Blind Spots (1):" in miss_out
    assert "Blast Radius:" in miss_out
    assert miss_out.index("Blind Spots") < miss_out.index("Blast Radius")
    assert "unmodeled target" in miss_out


def test_cli_model_get_trace_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_get:
        cli_main(["model", "get", "--trace", "py/tau/domain/system_model.py"])
    assert exc_get.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert "behavior.reflexion_drift_check" in payload["behaviors"]
    assert payload["blind_spots"] == []


def test_extract_behavior_paths_rejects_traversal_and_absolute_paths(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ok.py").write_text("# ok\n", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("outside\n", encoding="utf-8")

    model = SystemModel(
        behaviors={
            "behavior.confined_check": BehaviorSpec(
                id="behavior.confined_check",
                summary="Check path confinement",
                implemented_by=(
                    "ok.py",
                    "../secret.txt",
                    str(outside.resolve()),
                    ".",
                ),
                multi_impl_rationale="Testing confinement",
                conformance_suite="../secret.txt",
            ),
        },
    )

    port = RepoSystemModelExtractor(process=build_process())
    facts = port.extract_facts(model, repo_root=repo)
    assert [(f.subject_id, f.source_path) for f in facts] == [
        ("behavior.confined_check", "ok.py"),
    ]


@pytest.mark.parametrize(
    ("case_name", "overlay_cue"),
    [
        (
            "whitespace_only_rationale",
            """
package schemas
system_model: behaviors: "behavior.bad_ws_rationale": {
    summary: "Whitespace rationale"
    implemented_by: ["py/tau/domain/stack.py", "py/tau/domain/pr_gate.py"]
    multi_impl_rationale: "   "
    conformance_suite: "ex/test/tau/contracts/journal_conformance_test.exs"
}
""",
        ),
        (
            "whitespace_only_conformance_suite",
            """
package schemas
system_model: behaviors: "behavior.bad_ws_suite": {
    summary: "Whitespace suite"
    implemented_by: ["py/tau/domain/stack.py", "py/tau/domain/pr_gate.py"]
    multi_impl_rationale: "Valid rationale"
    conformance_suite: "   "
}
""",
        ),
        (
            "duplicate_implemented_by",
            """
package schemas
system_model: behaviors: "behavior.dup_paths": {
    summary: "Duplicate implementation paths"
    implemented_by: ["py/tau/domain/stack.py", "py/tau/domain/stack.py"]
    multi_impl_rationale: "Valid rationale"
    conformance_suite: "ex/test/tau/contracts/journal_conformance_test.exs"
}
""",
        ),
    ],
)
def test_cue_vet_rejects_behavior_whitespace_and_duplicate_impls(
    tmp_path: Path,
    case_name: str,
    overlay_cue: str,
) -> None:
    overlay_path = tmp_path / f"{case_name}.cue"
    overlay_path.write_text(overlay_cue, encoding="utf-8")
    result = subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            str(REPO_ROOT / "schemas" / "policy_algebra.cue"),
            str(REPO_ROOT / "schemas" / "system_model_defs.cue"),
            str(SYSTEM_MODEL_CUE),
            str(overlay_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0, f"expected CUE vet failure for {case_name}"


def test_rollout_target_missing_health_probe_fails_closed() -> None:
    with pytest.raises(TypeError):
        RolloutTargetSpec(  # type: ignore[call-arg]
            id="target.missing_probe",
            description="Target missing required health_probe",
            kind="control_plane",
            stage=1,
            channel="stable",
            artifact_kind="container_image",
            trust_boundary="boundary.primary",
        )

    with pytest.raises(KeyError, match="health_probe"):
        _parse_rollout_target(
            "target.missing_probe",
            {
                "description": "Target missing required health_probe",
                "kind": "control_plane",
                "stage": 1,
                "channel": "stable",
                "artifact_kind": "container_image",
                "trust_boundary": "boundary.primary",
                "require_attestation": True,
            },
        )


def test_repo_extractor_loads_ci_worker_pool_and_workers() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    model = port.load_model(SYSTEM_MODEL_CUE)
    assert "ci_pool.primary_private" in model.ci_worker_pools
    pool = model.ci_worker_pools["ci_pool.primary_private"]
    assert pool.trust_boundary == "boundary.primary"
    assert pool.ci_principal == "principal.ci_app"
    assert pool.repo_visibility == "private"
    assert pool.reject_fork_prs is True
    assert "ci_worker.tier1_primary" in pool.workers
    assert "ci_worker.tier2_fallback" in pool.workers
    assert pool.workers["ci_worker.tier1_primary"].priority == 1
    assert pool.workers["ci_worker.tier2_fallback"].priority == 2


def test_ci_worker_pause_policy_missing_required_fields_fails_closed() -> None:
    with pytest.raises(TypeError):
        CiWorkerPausePolicySpec(  # type: ignore[call-arg]
            drain_active_lease=True,
        )

    with pytest.raises(TypeError):
        CiWorkerPausePolicySpec(  # type: ignore[call-arg]
            allowed_reasons=("manual",),
        )

    base_worker = {
        "description": "Tier-1 worker",
        "priority": 1,
        "trust_boundary": "boundary.primary",
        "availability": "active",
        "capabilities": ["darwin_arm64", "tau_ci"],
    }

    with pytest.raises(KeyError, match="allowed_reasons"):
        _parse_ci_worker_node(
            "ci_worker.missing_allowed_reasons",
            {**base_worker, "pause_policy": {"drain_active_lease": True}},
        )

    with pytest.raises(KeyError, match="drain_active_lease"):
        _parse_ci_worker_node(
            "ci_worker.missing_drain_active_lease",
            {**base_worker, "pause_policy": {"allowed_reasons": ["manual"]}},
        )


def test_ci_worker_node_missing_capabilities_fails_closed() -> None:
    with pytest.raises(TypeError):
        CiWorkerNodeSpec(  # type: ignore[call-arg]
            id="ci_worker.missing_caps",
            description="Worker missing capabilities",
            priority=1,
            trust_boundary="boundary.primary",
            availability="active",
        )

    with pytest.raises(KeyError, match="capabilities"):
        _parse_ci_worker_node(
            "ci_worker.missing_caps",
            {
                "description": "Worker missing capabilities",
                "priority": 1,
                "trust_boundary": "boundary.primary",
                "availability": "active",
            },
        )


def test_ci_worker_pool_missing_required_fields_fails_closed() -> None:
    sample_worker = CiWorkerNodeSpec(
        id="ci_worker.tier1",
        description="Tier-1 worker",
        priority=1,
        trust_boundary="boundary.primary",
        availability="active",
        capabilities=("darwin_arm64", "tau_ci"),
    )

    with pytest.raises(TypeError):
        CiWorkerPoolSpec(  # type: ignore[call-arg]
            id="ci_pool.missing_workers",
            description="Pool missing workers",
            trust_boundary="boundary.primary",
            ci_principal="principal.ci_app",
            repo_visibility="private",
            failover_grace_seconds=30,
            heartbeat_stale_seconds=45,
            max_infra_retries=2,
            reject_fork_prs=True,
        )

    with pytest.raises(TypeError):
        CiWorkerPoolSpec(  # type: ignore[call-arg]
            id="ci_pool.missing_reject_fork_prs",
            description="Pool missing reject_fork_prs",
            trust_boundary="boundary.primary",
            ci_principal="principal.ci_app",
            repo_visibility="private",
            failover_grace_seconds=30,
            heartbeat_stale_seconds=45,
            max_infra_retries=2,
            workers={"ci_worker.tier1": sample_worker},
        )

    base_pool = {
        "description": "Pool missing required field",
        "trust_boundary": "boundary.primary",
        "ci_principal": "principal.ci_app",
        "repo_visibility": "private",
        "failover_grace_seconds": 30,
        "heartbeat_stale_seconds": 45,
        "max_infra_retries": 2,
    }

    with pytest.raises(KeyError, match="workers"):
        _parse_ci_worker_pool(
            "ci_pool.missing_workers",
            {**base_pool, "reject_fork_prs": True},
        )

    with pytest.raises(KeyError, match="reject_fork_prs"):
        _parse_ci_worker_pool(
            "ci_pool.missing_reject_fork_prs",
            {
                **base_pool,
                "workers": {
                    "ci_worker.tier1": {
                        "description": "Tier-1 worker",
                        "priority": 1,
                        "trust_boundary": "boundary.primary",
                        "availability": "active",
                        "capabilities": ["darwin_arm64", "tau_ci"],
                    }
                },
            },
        )
