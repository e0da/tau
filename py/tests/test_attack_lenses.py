"""Unit tests for pure Axis 3 Attack Lens routing and falsification rules (#668)."""

from __future__ import annotations

import pytest

from tau.contracts.system_model import (
    AssumptionSpec,
    BackingServiceSpec,
    BehaviorSpec,
    ClaimSpec,
    ProcessSpec,
    StoreSpec,
    SurfaceSpec,
    SystemModel,
    TrustBoundarySpec,
)
from tau.domain.attack_lenses import (
    ALL_ATTACK_LENSES,
    ATTACK_LENS_CATALOG,
    FalsificationBreak,
    FalsificationEvidence,
    FalsificationHypothesis,
    get_attack_lens,
    select_attack_lenses,
    select_cross_model_reviewers,
    validate_falsification_evidence,
)


def _sample_model() -> SystemModel:
    return SystemModel(
        processes={
            "process.cli": ProcessSpec(
                id="process.cli",
                workspace="py",
                kind="invocation",
                bound_to=("py/tau/entrypoints/cli.py",),
            ),
            "process.server": ProcessSpec(
                id="process.server",
                workspace="ex",
                kind="service",
                bound_to=("ex/lib/tau/entrypoints/application.ex",),
                supervised_children=("Tau.Journal.Repo",),
            ),
        },
        backing_services={
            "backing.postgres": BackingServiceSpec(
                id="backing.postgres",
                kind="relational_db",
                description="Durable PostgreSQL store.",
            ),
            "backing.host_vault": BackingServiceSpec(
                id="backing.host_vault",
                kind="secret_vault",
                description="Host-resident secret vault.",
            ),
            "backing.local_fs": BackingServiceSpec(
                id="backing.local_fs",
                kind="filesystem",
                description="Host-local filesystem.",
            ),
        },
        stores={
            "store.journal": StoreSpec(
                id="store.journal",
                role="owner",
                scope="fleet",
                hosted_by="backing.postgres",
                owner_process="process.server",
                bound_to=("ex/lib/tau/adapters/journal/repo.ex",),
                intent_owner="maintainer",
            ),
            "store.vault": StoreSpec(
                id="store.vault",
                role="owner",
                scope="fleet",
                hosted_by="backing.host_vault",
                owner_process="process.server",
                bound_to=("ex/lib/tau/adapters/vault.ex",),
                intent_owner="maintainer",
            ),
            "store.local_cache": StoreSpec(
                id="store.local_cache",
                role="cache",
                scope="machine",
                hosted_by="backing.local_fs",
                owner_process="process.cli",
                bound_to=("py/tau/adapters/local_cache.py",),
                intent_owner="maintainer",
            ),
        },
        surfaces={
            "surface.cli": SurfaceSpec(
                id="surface.cli",
                kind="cli",
                bound_to=("py/tau/entrypoints/cli.py",),
            ),
            "surface.http": SurfaceSpec(
                id="surface.http",
                kind="http",
                bound_to=("ex/lib/tau/entrypoints/router.ex",),
            ),
            "surface.metrics": SurfaceSpec(
                id="surface.metrics",
                kind="internal_telemetry",
                bound_to=("py/tau/internal/metrics.py",),
            ),
        },
        assumptions={
            "assumption.rls": AssumptionSpec(
                id="assumption.rls",
                statement="PostgreSQL enforces RLS.",
                status="verified",
                owner="maintainer",
            ),
        },
        behaviors={
            "behavior.drift": BehaviorSpec(
                id="behavior.drift",
                summary="Compute Reflexion drift.",
                implemented_by=("py/tau/domain/system_model.py",),
                surfaces=("surface.cli",),
                claims=("claim.structural",),
            ),
            "behavior.unproven": BehaviorSpec(
                id="behavior.unproven",
                summary="Calibrate classifier.",
                implemented_by=("py/tau/domain/calibration.py",),
                claims=("claim.calibration",),
            ),
        },
        claims={
            "claim.rls_isolation": ClaimSpec(
                id="claim.rls_isolation",
                goal="Tenant isolation under RLS.",
                property_class="hyperproperty",
                subjects=("store.journal", "surface.http"),
                required_evidence="model_checked",
                observed_evidence="model_checked",
                conformance_bridge="ex/test/conformance.exs",
                assumptions=("assumption.rls",),
                open_defeaters=(),
            ),
            "claim.durability": ClaimSpec(
                id="claim.durability",
                goal="No silent drop on crash.",
                property_class="safety",
                subjects=("store.journal",),
                required_evidence="model_checked",
                observed_evidence="simulated",
                conformance_bridge="ex/test/conformance.exs",
                assumptions=(),
                open_defeaters=(),
            ),
            "claim.structural": ClaimSpec(
                id="claim.structural",
                goal="Single owner placement.",
                property_class="structural",
                subjects=("store.local_cache",),
                required_evidence="types",
                observed_evidence="types",
                conformance_bridge="py/tests/test_system_model.py",
                assumptions=(),
                open_defeaters=(),
            ),
            "claim.calibration": ClaimSpec(
                id="claim.calibration",
                goal="Calibrated rework outcomes.",
                property_class="statistical",
                subjects=("behavior.unproven",),
                required_evidence="runtime_monitor",
                observed_evidence="runtime_monitor",
                conformance_bridge="models/rework.qnt",
                assumptions=(),
                open_defeaters=("Needs n >= 20 matured positives",),
            ),
        },
    )


def test_catalog_has_all_six_named_lenses() -> None:
    assert len(ALL_ATTACK_LENSES) == 6
    assert set(ATTACK_LENS_CATALOG) == set(ALL_ATTACK_LENSES)
    for lens_id in ALL_ATTACK_LENSES:
        spec = get_attack_lens(lens_id)
        assert spec.id == lens_id
        assert spec.name
        assert spec.question
        assert spec.focus_areas


def test_empty_and_doc_only_paths_route_to_tier_0() -> None:
    empty = select_attack_lenses(["", "  ", ".", "./"])
    assert empty.tier == "tier_0"
    assert empty.lens_ids == ()
    assert not empty.requires_red_team

    docs_only = select_attack_lenses(
        ["docs/standards/testing-and-ci.md", "README.md", "schemas/generated/out.json"],
        model=_sample_model(),
    )
    assert docs_only.tier == "tier_0"
    assert docs_only.lens_ids == ()
    assert docs_only.unmodeled_paths == ()
    assert not docs_only.requires_red_team


def test_path_normalization_and_order_determinism() -> None:
    first = select_attack_lenses(["./Dockerfile", "py/tau/domain/foo.py/", "Dockerfile"])
    second = select_attack_lenses(["py/tau/domain/foo.py", "Dockerfile"])
    assert first == second
    assert first.touched_paths == ("Dockerfile", "py/tau/domain/foo.py")


def test_path_only_rules_select_expected_lenses() -> None:
    deploy = select_attack_lenses(["Dockerfile.prod"])
    assert deploy.lens_ids == ("deployment_reality",)
    assert deploy.tier == "tier_2"
    assert deploy.requires_red_team

    hostile = select_attack_lenses(["py/tau/adapters/http_client.py"])
    assert hostile.lens_ids == ("hostile_input",)
    assert hostile.tier == "tier_1"
    assert not hostile.requires_red_team

    concurrency = select_attack_lenses(["py/tau/util/outbox_helper.py"])
    assert concurrency.lens_ids == ("concurrency_crash_replay",)
    assert concurrency.tier == "tier_2"

    security = select_attack_lenses([".github/workflows/ci.yml"])
    assert "deployment_reality" in security.lens_ids
    assert "security_trust_boundary" in security.lens_ids
    assert security.tier == "tier_2"

    tautology = select_attack_lenses(["py/tests/test_sample.py"])
    assert tautology.lens_ids == ("silent_fallback_tautology",)
    assert tautology.tier == "tier_1"
    assert not tautology.requires_red_team


def test_boundary_aware_tokenization_avoids_substring_false_positives() -> None:
    benign_paths = [
        "py/tau/util/urls.py",
        "py/tau/util/author.py",
        "py/tau/util/clock.py",
        "py/tau/util/business.py",
        "py/tau/util/client.py",
        "py/tau/util/aggregate.py",
        ".hidden/plain.txt",
    ]
    for path in benign_paths:
        res = select_attack_lenses([path])
        assert res.lens_ids == (), f"unexpected lenses for {path}: {res.lens_ids}"
        assert res.tier == "tier_1"

    compound = select_attack_lenses(["py/tau/util/pr_gate.py", "py/tau/util/github_app/cfg.py"])
    assert "security_trust_boundary" in compound.lens_ids
    assert "silent_fallback_tautology" in compound.lens_ids


def test_model_backed_routing_for_stores_processes_surfaces_and_claims() -> None:
    model = _sample_model()

    journal = select_attack_lenses(["ex/lib/tau/adapters/journal/repo.ex"], model=model)
    assert "store.journal" in journal.matched_subjects
    assert "backing.postgres" in journal.matched_subjects
    assert "process.server" in journal.matched_subjects
    assert "claim.rls_isolation" in journal.matched_subjects
    assert "claim.durability" in journal.matched_subjects
    assert set(journal.lens_ids) == {
        "deployment_reality",
        "hostile_input",
        "concurrency_crash_replay",
        "security_trust_boundary",
        "silent_fallback_tautology",
    }
    assert journal.tier == "tier_2"
    assert journal.requires_red_team
    assert journal.unmodeled_paths == ()

    vault = select_attack_lenses(["ex/lib/tau/adapters/vault.ex"], model=model)
    assert "backing.host_vault" in vault.matched_subjects
    assert "security_trust_boundary" in vault.lens_ids
    assert "concurrency_crash_replay" in vault.lens_ids
    assert vault.tier == "tier_2"

    local_cache = select_attack_lenses(["py/tau/adapters/local_cache.py"], model=model)
    assert "store.local_cache" in local_cache.matched_subjects
    assert "backing.local_fs" in local_cache.matched_subjects
    assert "process.cli" in local_cache.matched_subjects
    assert "claim.structural" in local_cache.matched_subjects
    assert "deployment_reality" in local_cache.lens_ids
    assert "concurrency_crash_replay" in local_cache.lens_ids
    assert "security_trust_boundary" not in local_cache.lens_ids


def test_model_backed_routing_for_surfaces_behaviors_and_unmodeled_paths() -> None:
    model = _sample_model()

    http = select_attack_lenses(["ex/lib/tau/entrypoints/router.ex"], model=model)
    assert "surface.http" in http.matched_subjects
    assert "hostile_input" in http.lens_ids
    assert "security_trust_boundary" in http.lens_ids

    internal = select_attack_lenses(["py/tau/internal/metrics.py"], model=model)
    assert internal.matched_subjects == ("surface.metrics",)
    assert internal.lens_ids == ()
    assert internal.tier == "tier_1"

    behavior = select_attack_lenses(["py/tau/domain/calibration.py"], model=model)
    assert "behavior.unproven" in behavior.matched_subjects
    assert "claim.calibration" in behavior.matched_subjects
    assert behavior.lens_ids == ("silent_fallback_tautology", "requirement_provenance")
    assert any(
        t.source_kind == "claim" and t.source_id == "claim.calibration"
        for item in behavior.selected_lenses
        for t in item.triggers
    )

    drift = select_attack_lenses(["py/tau/domain/system_model.py"], model=model)
    assert "behavior.drift" in drift.matched_subjects
    assert "surface.cli" in drift.matched_subjects
    assert "hostile_input" in drift.lens_ids
    assert "silent_fallback_tautology" in drift.lens_ids
    assert drift.tier == "tier_2"

    unmodeled = select_attack_lenses(["assets/icon.svg"], model=model)
    assert unmodeled.unmodeled_paths == ("assets/icon.svg",)
    assert unmodeled.tier == "tier_1"


def test_tier_2_threshold_and_validation() -> None:
    small = select_attack_lenses(["a.txt", "b.txt"], tier2_path_threshold=2)
    assert small.tier == "tier_1"

    large = select_attack_lenses(["a.txt", "b.txt", "c.txt"], tier2_path_threshold=2)
    assert large.tier == "tier_2"
    assert not large.requires_red_team

    with pytest.raises(ValueError, match="tier2_path_threshold"):
        select_attack_lenses(["a.txt"], tier2_path_threshold=0)


def test_doc_path_bound_in_model_is_not_tier_0() -> None:
    model = SystemModel(
        surfaces={
            "surface.doc_spec": SurfaceSpec(
                id="surface.doc_spec",
                kind="internal_doc",
                bound_to=("docs/special.md",),
            )
        }
    )
    res = select_attack_lenses(["docs/special.md"], model=model)
    assert res.matched_subjects == ("surface.doc_spec",)
    assert res.tier == "tier_1"


def test_validate_falsification_evidence_pass_and_fail_rules() -> None:
    valid_pass = FalsificationEvidence(
        verdict="pass",
        hypotheses=(
            FalsificationHypothesis(
                lens_id="hostile_input",
                hypothesis="Bracketed query param ?x[]=1 crashes parser",
                why_resisted="Router validates scalar string before coercion.",
            ),
            FalsificationHypothesis(
                lens_id="silent_fallback_tautology",
                hypothesis="Broken implementation passes unit test via mock",
                why_resisted="Test exercises pure domain function without mocks.",
            ),
        ),
    )
    assert validate_falsification_evidence(valid_pass) == ()
    assert (
        validate_falsification_evidence(
            valid_pass,
            required_lenses=("hostile_input", "silent_fallback_tautology"),
        )
        == ()
    )
    missing_lens_errors = validate_falsification_evidence(
        valid_pass,
        required_lenses=("hostile_input", "security_trust_boundary"),
    )
    assert len(missing_lens_errors) == 1
    assert "security_trust_boundary" in missing_lens_errors[0]

    rubber_stamp = FalsificationEvidence(verdict="pass")
    assert len(validate_falsification_evidence(rubber_stamp)) == 1

    pass_with_break_and_blank = FalsificationEvidence(
        verdict="pass",
        hypotheses=(
            FalsificationHypothesis("hostile_input", " ", "ok"),
            FalsificationHypothesis("hostile_input", "valid", " "),
        ),
        breaks=(
            FalsificationBreak(
                lens_id="hostile_input",
                location="router.py:12",
                counterexample="?x[]=1",
                violated_invariant="no 500 on malformed query",
            ),
        ),
    )
    pass_errors = validate_falsification_evidence(pass_with_break_and_blank)
    assert len(pass_errors) == 3

    valid_fail = FalsificationEvidence(
        verdict="fail",
        breaks=(
            FalsificationBreak(
                lens_id="security_trust_boundary",
                location="vault.py:42",
                counterexample="cross-boundary write with external principal",
                violated_invariant="claim.trust_boundary_isolation",
            ),
        ),
    )
    assert validate_falsification_evidence(valid_fail) == ()

    empty_fail = FalsificationEvidence(verdict="fail")
    assert len(validate_falsification_evidence(empty_fail)) == 1

    incomplete_fail = FalsificationEvidence(
        verdict="fail",
        breaks=(
            FalsificationBreak(
                lens_id="deployment_reality",
                location="",
                counterexample="missing wheel file",
                violated_invariant=" ",
            ),
        ),
    )
    assert len(validate_falsification_evidence(incomplete_fail)) == 2

    with pytest.raises(ValueError, match="min_hypotheses"):
        validate_falsification_evidence(valid_pass, min_hypotheses=0)


def test_select_cross_model_reviewers_respects_trust_boundary() -> None:
    primary = TrustBoundarySpec(
        id="boundary.primary",
        description="Primary boundary",
        allowed_harnesses=("claude", " codex ", "CODEX", " ", "antigravity"),
        authority_profile="three_principal",
    )
    assert select_cross_model_reviewers("Claude", primary) == ("codex", "antigravity")

    single = TrustBoundarySpec(
        id="boundary.single",
        description="Single-harness boundary",
        allowed_harnesses=("claude",),
        authority_profile="advisory",
    )
    assert select_cross_model_reviewers("claude", single) == ()

    with pytest.raises(ValueError, match="author_harness"):
        select_cross_model_reviewers("   ", primary)


def test_requirement_provenance_lens_triggers_on_schema_constraint_validation_domain_paths() -> (
    None
):
    for path in (
        "schemas/channels.cue",
        "migrations/001_user_constraints.sql",
        "py/tau/app/validation.py",
        "ex/lib/app/email_constraint.ex",
        "py/tau/domain/rules.py",
    ):
        res = select_attack_lenses([path])
        assert "requirement_provenance" in res.lens_ids, f"missing provenance lens for {path}"

    spec = get_attack_lens("requirement_provenance")
    assert "WIP" in spec.name
    assert "authoritative requirement" in spec.question

    benign = select_attack_lenses(["py/tau/util/clock.py"])
    assert "requirement_provenance" not in benign.lens_ids
