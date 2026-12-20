"""Pure unit tests for the Reflexion drift engine and Model Room queries (#648, #649)."""

from __future__ import annotations

from tau.contracts.system_model import (
    AssumptionSpec,
    BackingServiceSpec,
    ClaimSpec,
    ExtractedFact,
    ProcessSpec,
    StoreSpec,
    SurfaceSpec,
    SystemModel,
)
from tau.domain.system_model import (
    audit_claims,
    compute_reflexion_drift,
    query_assumptions,
    query_impact,
    query_owner,
    query_view,
    query_where,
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
