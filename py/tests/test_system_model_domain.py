"""Pure unit tests for the Reflexion drift engine and Model Room queries (#648, #649)."""

from __future__ import annotations

from tau.contracts.system_model import (
    AssumptionSpec,
    BackingServiceSpec,
    BehaviorSpec,
    CiWorkerNodeSpec,
    CiWorkerPoolSpec,
    ClaimSpec,
    DraftToReadyPolicySpec,
    ExtractedFact,
    ProcessSpec,
    QuorumRequirementSpec,
    ReadyToMergePolicySpec,
    ReviewGroupSpec,
    ReviewPolicySpec,
    RolloutPolicySpec,
    RolloutTargetSpec,
    StoreSpec,
    SurfaceSpec,
    SystemModel,
    TrustBoundarySpec,
)
from tau.domain.system_model import (
    audit_claims,
    build_model_slice,
    compute_reflexion_drift,
    query_assumptions,
    query_impact,
    query_owner,
    query_view,
    query_where,
    trace_target,
)


def _sample_model() -> SystemModel:
    return SystemModel(
        processes={
            "process.tau_cli": ProcessSpec(
                id="process.tau_cli",
                workspace="py",
                kind="invocation",
                bound_to=("py/tau/entrypoints/cli.py",),
            ),
            "process.tau_server": ProcessSpec(
                id="process.tau_server",
                workspace="ex",
                kind="service",
                bound_to=("ex/lib/tau/entrypoints/application.ex",),
                supervised_children=(
                    "Tau.Journal.Repo",
                    "Tau.Adapters.Journal.OutboxRelay",
                    "Tau.Missing",
                ),
            ),
        },
        backing_services={
            "backing.postgres": BackingServiceSpec(
                id="backing.postgres",
                kind="relational_db",
                description="Postgres",
            ),
            "backing.local_fs": BackingServiceSpec(
                id="backing.local_fs",
                kind="filesystem",
                description="Local FS",
            ),
        },
        stores={
            "store.deck_state": StoreSpec(
                id="store.deck_state",
                role="owner",
                scope="fleet",
                hosted_by="backing.postgres",
                owner_process="process.tau_server",
                bound_to=("py/tau/adapters/deck_fs.py",),
                intent_owner="maintainer",
            ),
            "store.local_outbox": StoreSpec(
                id="store.local_outbox",
                role="outbox",
                scope="machine",
                hosted_by="backing.local_fs",
                owner_process="process.tau_cli",
                bound_to=("py/tau/adapters/telemetry.py",),
                intent_owner="maintainer",
            ),
        },
        surfaces={
            "surface.cli": SurfaceSpec(
                id="surface.cli",
                kind="cli",
                bound_to=("py/tau/entrypoints/cli.py",),
            ),
        },
        assumptions={
            "assumption.rls": AssumptionSpec(
                id="assumption.rls",
                statement="RLS enforced",
                status="unverified",
                owner="maintainer",
            ),
        },
        claims={
            "claim.outbox_once": ClaimSpec(
                id="claim.outbox_once",
                goal="Outbox delivers once",
                property_class="safety",
                subjects=("process.tau_server", "store.deck_state"),
                required_evidence="model_checked",
                observed_evidence="simulated",
                conformance_bridge="ex/test/journal_test.exs",
                assumptions=("assumption.rls",),
                open_defeaters=("OutboxRelay unwired",),
            ),
        },
    )


def test_reflexion_drift_detects_convergences_divergences_and_absences() -> None:
    model = _sample_model()
    facts = (
        ExtractedFact(
            kind="local_store_write",
            subject_id="store.deck_state",
            source_path="py/tau/adapters/deck_fs.py",
            detail=".jsonl",
        ),
        ExtractedFact(
            kind="otp_child_supervised",
            subject_id="process.tau_server",
            source_path="ex/lib/tau/entrypoints/journal/runtime.ex",
            detail="Tau.Journal.Repo",
        ),
        ExtractedFact(
            kind="otp_module_defined",
            subject_id="process.tau_server",
            source_path="ex/lib/tau/adapters/journal/outbox_relay.ex",
            detail="Tau.Adapters.Journal.OutboxRelay",
        ),
    )

    report = compute_reflexion_drift(model, facts)

    assert len(report.convergences) == 2  # store.local_outbox + Tau.Journal.Repo
    assert len(report.divergences) == 2  # store.deck_state + OutboxRelay
    assert len(report.absences) == 1  # Tau.Missing
    assert report.drift_count == 3
    assert report.open_defeater_count == 1


def test_claim_audit_flags_evidence_gap_defeaters_and_unverified_assumptions() -> None:
    audits = audit_claims(_sample_model())
    assert len(audits) == 1
    audit = audits[0]
    assert audit.claim_id == "claim.outbox_once"
    assert audit.evidence_gap is True
    assert audit.open_defeaters == ("OutboxRelay unwired",)
    assert audit.unverified_assumptions == ("assumption.rls",)


def test_model_queries_where_owner_view_impact_assumptions() -> None:
    model = _sample_model()

    assert query_where(model, "py/tau/entrypoints/cli.py") == ("process.tau_cli", "surface.cli")
    owner = query_owner(model, "store.deck_state")
    assert owner is not None
    assert owner.hosted_by == "backing.postgres"
    assert owner.owner_process == "process.tau_server"

    view = query_view(model, "store.deck_state", depth=1)
    assert view["root"] == "store.deck_state"
    nodes = view["nodes"]
    assert isinstance(nodes, list)
    assert "backing.postgres" in nodes
    assert "process.tau_server" in nodes
    assert "claim.outbox_once" in nodes

    impact = query_impact(model, "backing.postgres")
    assert impact["stores"] == ("store.deck_state",)
    assert impact["claims"] == ("claim.outbox_once",)
    assert impact["processes"] == ("process.tau_server",)

    assumptions = query_assumptions(model)
    assert [a.id for a in assumptions] == ["assumption.rls"]


def test_behavior_redundancy_guard_accepts_justified_multi_impl_and_existing_paths() -> None:
    model = SystemModel(
        behaviors={
            "behavior.outbox_sync": BehaviorSpec(
                id="behavior.outbox_sync",
                summary="Sync outbox across CLI and server",
                implemented_by=(
                    "py/tau/adapters/journal_outbox.py",
                    "ex/lib/tau/adapters/journal/postgres.ex",
                ),
                multi_impl_rationale="Offline CLI staging plus canonical server ingestion.",
                conformance_suite="ex/test/tau/contracts/journal_conformance_test.exs",
            ),
        },
    )
    facts = (
        ExtractedFact(
            kind="bound_path_exists",
            subject_id="behavior.outbox_sync",
            source_path="py/tau/adapters/journal_outbox.py",
            detail="exists",
        ),
        ExtractedFact(
            kind="bound_path_exists",
            subject_id="behavior.outbox_sync",
            source_path="ex/lib/tau/adapters/journal/postgres.ex",
            detail="exists",
        ),
        ExtractedFact(
            kind="bound_path_exists",
            subject_id="behavior.outbox_sync",
            source_path="ex/test/tau/contracts/journal_conformance_test.exs",
            detail="exists",
        ),
    )

    report = compute_reflexion_drift(model, facts)

    assert report.divergences == ()
    assert report.absences == ()
    assert len(report.convergences) == 4
    assert any(f.category == "behavior_redundancy" for f in report.convergences)
    assert any(f.category == "behavior_conformance" for f in report.convergences)


def test_behavior_redundancy_guard_rejects_unjustified_multi_impl_and_missing_paths() -> None:
    model = SystemModel(
        behaviors={
            "behavior.dup_missing_both": BehaviorSpec(
                id="behavior.dup_missing_both",
                summary="Duplicated without rationale or suite",
                implemented_by=("py/a.py", "py/b.py"),
            ),
            "behavior.dup_missing_suite": BehaviorSpec(
                id="behavior.dup_missing_suite",
                summary="Duplicated without suite",
                implemented_by=("py/c.py", "py/d.py"),
                multi_impl_rationale="Two runtimes",
                conformance_suite="   ",
            ),
            "behavior.single_missing_path": BehaviorSpec(
                id="behavior.single_missing_path",
                summary="Single implementation with missing file",
                implemented_by=("py/missing.py",),
            ),
        },
    )
    facts = (
        ExtractedFact(
            kind="bound_path_exists",
            subject_id="behavior.dup_missing_both",
            source_path="py/a.py",
            detail="exists",
        ),
    )

    report = compute_reflexion_drift(model, facts)

    div_by_id = {f.subject_id: f for f in report.divergences}
    assert "behavior.dup_missing_both" in div_by_id
    assert "multi_impl_rationale" in div_by_id["behavior.dup_missing_both"].message
    assert "conformance_suite" in div_by_id["behavior.dup_missing_both"].message
    assert "behavior.dup_missing_suite" in div_by_id
    assert "conformance_suite" in div_by_id["behavior.dup_missing_suite"].message
    assert "behavior.single_missing_path" not in div_by_id

    absent_paths = {(f.subject_id, f.source_path) for f in report.absences}
    assert ("behavior.dup_missing_both", "py/b.py") in absent_paths
    assert ("behavior.single_missing_path", "py/missing.py") in absent_paths


def test_trace_target_hit_and_blind_spots() -> None:
    base = _sample_model()
    model = SystemModel(
        processes=base.processes,
        backing_services=base.backing_services,
        stores=base.stores,
        surfaces=base.surfaces,
        assumptions=base.assumptions,
        behaviors={
            "behavior.cli_entry": BehaviorSpec(
                id="behavior.cli_entry",
                summary="CLI command dispatch",
                implemented_by=("py/tau/entrypoints/cli.py",),
                surfaces=("surface.cli",),
                claims=("claim.outbox_once",),
            ),
            "behavior.unguarded_dup": BehaviorSpec(
                id="behavior.unguarded_dup",
                summary="Unguarded multi-impl behavior",
                implemented_by=("py/a.py", "py/b.py"),
            ),
        },
        claims=base.claims,
    )

    # Hit by repo path
    hit_path = trace_target(model, "py/tau/entrypoints/cli.py")
    assert "behavior.cli_entry" in hit_path.behaviors
    assert "process.tau_cli" in hit_path.processes
    assert "surface.cli" in hit_path.surfaces
    assert "claim.outbox_once" in hit_path.claims
    assert any("evidence gap" in s for s in hit_path.blind_spots)
    assert any("open defeater" in s for s in hit_path.blind_spots)
    assert any("unverified assumption" in s for s in hit_path.blind_spots)

    # Hit by spine ID (behavior with redundancy violation & no claim)
    hit_id = trace_target(model, "behavior.unguarded_dup")
    assert hit_id.behaviors == ("behavior.unguarded_dup",)
    assert any("missing required" in s for s in hit_id.blind_spots)
    assert any("no GSN #Claim" in s for s in hit_id.blind_spots)

    # Store with no behavior
    store_trace = trace_target(model, "store.local_outbox")
    assert store_trace.stores == ("store.local_outbox",)
    assert "no #Behavior covers this target" in store_trace.blind_spots
    assert "no GSN #Claim covers this target" in store_trace.blind_spots

    # Completely unmodeled target -> explicit blind spot
    miss = trace_target(model, "py/tau/domain/unmodeled.py")
    assert miss.behaviors == ()
    assert miss.processes == ()
    assert miss.stores == ()
    assert miss.surfaces == ()
    assert miss.claims == ()
    assert len(miss.blind_spots) == 1
    assert "unmodeled target" in miss.blind_spots[0]

    # Normalized path and ID resolution
    norm = trace_target(model, "./behavior.cli_entry")
    assert "behavior.cli_entry" in norm.behaviors


def test_behavior_missing_conformance_suite_on_disk_produces_absence() -> None:
    model = SystemModel(
        behaviors={
            "behavior.outbox_sync": BehaviorSpec(
                id="behavior.outbox_sync",
                summary="Sync outbox across CLI and server",
                implemented_by=("py/a.py", "ex/b.ex"),
                multi_impl_rationale="Two runtimes",
                conformance_suite="ex/test/nonexistent_conformance_test.exs",
            ),
        },
    )
    facts = (
        ExtractedFact(
            kind="bound_path_exists",
            subject_id="behavior.outbox_sync",
            source_path="py/a.py",
            detail="exists",
        ),
        ExtractedFact(
            kind="bound_path_exists",
            subject_id="behavior.outbox_sync",
            source_path="ex/b.ex",
            detail="exists",
        ),
    )

    report = compute_reflexion_drift(model, facts)

    assert report.divergences == ()
    assert len(report.absences) == 1
    assert report.absences[0].category == "behavior_conformance"
    assert report.absences[0].source_path == "ex/test/nonexistent_conformance_test.exs"


def test_trace_target_segment_boundary_and_dotfile_normalization() -> None:
    model = SystemModel(
        behaviors={
            "behavior.pr_gate": BehaviorSpec(
                id="behavior.pr_gate",
                summary="Evaluate PR gate",
                implemented_by=("py/tau/domain/pr_gate.py",),
            ),
            "behavior.ci_workflow": BehaviorSpec(
                id="behavior.ci_workflow",
                summary="CI workflow checks",
                implemented_by=(".github/workflows/ci.yml",),
            ),
        },
    )

    # Partial filename prefix must NOT match across segment boundary
    no_match = trace_target(model, "py/tau/domain/pr")
    assert no_match.behaviors == ()
    assert any("unmodeled target" in s for s in no_match.blind_spots)

    # Directory segment boundary DOES match
    dir_match = trace_target(model, "py/tau/domain/")
    assert dir_match.behaviors == ("behavior.pr_gate",)

    # Leading ./ is stripped without mangling leading dot on .github/workflows
    dot_match = trace_target(model, "./.github/workflows")
    assert dot_match.behaviors == ("behavior.ci_workflow",)
    dot_exact = trace_target(model, ".github/workflows/ci.yml")
    assert dot_exact.behaviors == ("behavior.ci_workflow",)
    assert query_where(model, "github/workflows") == ()


def test_build_model_slice_includes_review_groups_and_policies() -> None:
    model = SystemModel(
        review_groups={
            "group.tier_1": ReviewGroupSpec(
                id="group.tier_1",
                description="Bot reviewers",
                trust_boundary="boundary.primary",
                member_kind="github_app",
                members=("principal.reviewer_app",),
            ),
            "group.tier_2": ReviewGroupSpec(
                id="group.tier_2",
                description="Human sovereigns",
                trust_boundary="boundary.primary",
                member_kind="human_sovereign",
                members=("principal.human_sovereign",),
            ),
        },
        review_policies={
            "review_policy.default_managed": ReviewPolicySpec(
                id="review_policy.default_managed",
                description="Default review policy",
                trust_boundary="boundary.primary",
                draft_to_ready=DraftToReadyPolicySpec(
                    quorums=(QuorumRequirementSpec(group="group.tier_1", min_approvals=1),),
                ),
                ready_to_merge=ReadyToMergePolicySpec(
                    require_draft_to_ready=True,
                    quorums=(QuorumRequirementSpec(group="group.tier_2", min_approvals=1),),
                    stacked_merge_method="merge",
                    standalone_merge_method="squash",
                ),
            ),
        },
    )

    slice_payload = build_model_slice(model, "review_policy.default_managed")
    assert "review_policy.default_managed" in slice_payload["included_ids"]
    assert "group.tier_1" in slice_payload["included_ids"]
    assert "group.tier_2" in slice_payload["included_ids"]


def test_build_model_slice_includes_rollout_policies_and_targets() -> None:
    model = SystemModel(
        trust_boundaries={
            "boundary.primary": TrustBoundarySpec(
                id="boundary.primary",
                description="Primary trust boundary",
                allowed_harnesses=("codex",),
                authority_profile="three_principal",
            ),
        },
        rollout_policies={
            "rollout_policy.default_managed": RolloutPolicySpec(
                id="rollout_policy.default_managed",
                description="Default staged fleet rollout policy",
                trust_boundary="boundary.primary",
                targets={
                    "target.control_plane_journal": RolloutTargetSpec(
                        id="target.control_plane_journal",
                        description="Stage-1 control plane",
                        kind="control_plane",
                        stage=1,
                        channel="stable",
                        artifact_kind="container_image",
                        trust_boundary="boundary.primary",
                        require_attestation=True,
                        health_probe="http_ready_ok",
                    ),
                    "target.fleet_workstation_cli": RolloutTargetSpec(
                        id="target.fleet_workstation_cli",
                        description="Stage-2 fleet host",
                        kind="fleet_host",
                        stage=2,
                        channel="stable",
                        artifact_kind="cli_bundle",
                        trust_boundary="boundary.primary",
                        require_attestation=True,
                        health_probe="cli_ok",
                    ),
                },
            ),
        },
    )

    policy_slice = build_model_slice(model, "rollout_policy.default_managed")
    assert "rollout_policy.default_managed" in policy_slice["included_ids"]
    assert "target.control_plane_journal" in policy_slice["included_ids"]
    assert "target.fleet_workstation_cli" in policy_slice["included_ids"]

    target_slice = build_model_slice(model, "target.control_plane_journal")
    assert "target.control_plane_journal" in target_slice["included_ids"]
    assert "rollout_policy.default_managed" in target_slice["included_ids"]

    boundary_slice = build_model_slice(model, "boundary.primary")
    assert "boundary.primary" in boundary_slice["included_ids"]
    assert "rollout_policy.default_managed" in boundary_slice["included_ids"]
    assert "target.control_plane_journal" in boundary_slice["included_ids"]
    assert "target.fleet_workstation_cli" in boundary_slice["included_ids"]


def test_build_model_slice_includes_ci_worker_pools_and_workers() -> None:
    model = SystemModel(
        trust_boundaries={
            "boundary.primary": TrustBoundarySpec(
                id="boundary.primary",
                description="Primary trust boundary",
                allowed_harnesses=("codex",),
                authority_profile="three_principal",
            ),
        },
        ci_worker_pools={
            "ci_pool.primary_private": CiWorkerPoolSpec(
                id="ci_pool.primary_private",
                description="Primary private fleet CI pool",
                trust_boundary="boundary.primary",
                ci_principal="principal.ci_app",
                repo_visibility="private",
                failover_grace_seconds=30,
                heartbeat_stale_seconds=45,
                max_infra_retries=2,
                reject_fork_prs=True,
                workers={
                    "ci_worker.tier1_primary": CiWorkerNodeSpec(
                        id="ci_worker.tier1_primary",
                        description="Tier-1 worker",
                        priority=1,
                        trust_boundary="boundary.primary",
                        availability="active",
                        capabilities=("darwin_arm64", "tau_ci"),
                    ),
                    "ci_worker.tier2_fallback": CiWorkerNodeSpec(
                        id="ci_worker.tier2_fallback",
                        description="Tier-2 worker",
                        priority=2,
                        trust_boundary="boundary.primary",
                        availability="active",
                        capabilities=("darwin_arm64", "tau_ci"),
                    ),
                },
            ),
        },
    )

    pool_slice = build_model_slice(model, "ci_pool.primary_private")
    assert "ci_pool.primary_private" in pool_slice["included_ids"]
    assert "ci_worker.tier1_primary" in pool_slice["included_ids"]
    assert "ci_worker.tier2_fallback" in pool_slice["included_ids"]

    worker_slice = build_model_slice(model, "ci_worker.tier1_primary")
    assert "ci_worker.tier1_primary" in worker_slice["included_ids"]
    assert "ci_pool.primary_private" in worker_slice["included_ids"]

    boundary_slice = build_model_slice(model, "boundary.primary")
    assert "ci_pool.primary_private" in boundary_slice["included_ids"]
    assert "ci_worker.tier1_primary" in boundary_slice["included_ids"]
