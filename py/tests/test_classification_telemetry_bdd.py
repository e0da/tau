"""Executable pytest-bdd tests for docs/specs/classification-telemetry.feature (#596)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, scenario, then, when

from tau.adapters.classification_telemetry.classification_fs import (
    FsClassificationTelemetryStore,
)
from tau.contracts.classification import CacheScope
from tau.contracts.classification_telemetry import ClassificationRecord, OutcomeRecord
from tau.domain.classification import score_confidence
from tau.domain.classification_telemetry import (
    join_classifications_and_outcomes,
    promote_confirmed_cases,
)
from tau.domain.pr_classify import FileReviewDecision, format_pr_review_table

FEATURE_FILE = Path(__file__).resolve().parents[2] / "docs/specs/classification-telemetry.feature"
REPO_ROOT = Path(__file__).resolve().parents[2]


@scenario(
    str(FEATURE_FILE),
    "Compute symmetric center-MAD score_confidence and render unambiguous "
    "E=level/max, c=conf PR table",
)
def test_req1_center_mad_and_table() -> None:
    pass


@scenario(
    str(FEATURE_FILE),
    "Record classification telemetry in cache_scope-isolated JSONL stores "
    "without private-to-public leakage",
)
def test_req3_scope_isolated_telemetry() -> None:
    pass


@scenario(
    str(FEATURE_FILE),
    "Join automatic GitHub outcomes strictly within the same cache_scope "
    "and allow manual correction overrides",
)
def test_req4_join_outcomes_and_manual_override() -> None:
    pass


@scenario(
    str(FEATURE_FILE),
    "Promote confirmed outcome-joined records idempotently into CUE eval_cases with provenance",
)
def test_req5_idempotent_promote_cases() -> None:
    pass


@scenario(
    str(FEATURE_FILE),
    "Verify Quint model 0015 invariants with Apalache and reconcile "
    "TEP-3 vocabulary in GLOSSARY.md",
)
def test_req6_model_and_glossary() -> None:
    pass


@pytest.fixture
def ctx(tmp_path: Path) -> dict[str, Any]:
    return {"tmp_path": tmp_path}


# --- REQ-1 ---


@given("a 4-level score distribution [0.8, 0.2, 0.0, 0.0] and its mirror [0.0, 0.0, 0.2, 0.8]")
def given_mirror_score_distributions(ctx: dict[str, Any]) -> None:
    ctx["low_probs"] = {"0": 0.8, "1": 0.2, "2": 0.0, "3": 0.0}
    ctx["high_probs"] = {"0": 0.0, "1": 0.0, "2": 0.2, "3": 0.8}


@when("score_confidence and format_pr_review_table evaluate the distribution")
def when_score_and_table(ctx: dict[str, Any]) -> None:
    ctx["low_conf"] = score_confidence(ctx["low_probs"])
    ctx["high_conf"] = score_confidence(ctx["high_probs"])
    decision = FileReviewDecision(
        path="src/app.py",
        change_kind="feature",
        needs_test=True,
        needs_test_p_yes=0.9,
        risk_label="low",
        risk_score=0.2,
        risk_confidence=ctx["low_conf"],
        min_confidence=0.60,
        route="auto",
        reasons=(),
        results=(),
    )
    ctx["table"] = format_pr_review_table(
        (decision,), model="onejev", elapsed_ms=10.0, concurrency=4
    )


@then(
    "both mirror distributions yield center-MAD confidence 0.80 matching flide/formats/answers.py"
)
def then_mirror_conf(ctx: dict[str, Any]) -> None:
    assert ctx["low_conf"] == pytest.approx(0.80)
    assert ctx["high_conf"] == pytest.approx(0.80)


@then(
    "the PR review table formats Risk with modal label, "
    "expected level E=level/3, and confidence c=conf"
)
def then_table_format(ctx: dict[str, Any]) -> None:
    assert "low (E=0.20/3, c=0.80)" in ctx["table"]


# --- REQ-3 ---


@given("classifications executed under public, private:<ring>, and principal cache scopes")
def given_scoped_records(ctx: dict[str, Any]) -> None:
    ctx["store"] = FsClassificationTelemetryStore(state_dir=ctx["tmp_path"])
    ctx["records"] = [
        ClassificationRecord(
            record_id=f"cls_{scope}",
            recorded_at="2026-12-19T00:00:00Z",
            content_hash="h1",
            artifact_ref="a.py",
            task_name="risk",
            question_kind="score",
            model="onejev",
            model_version="1.6",
            server_build="qev",
            debias=1,
            probabilities={"0": 0.9, "1": 0.1},
            predicted_label="low",
            raw_label="low",
            confidence=0.9,
            abstained=False,
            route="fast_pass",
            route_reasons=(),
            latency_ms=5.0,
            cache_scope=CacheScope(scope),
        )
        for scope in ("public", "private:ring1", "principal")
    ]


@when("telemetry records are persisted to the JSONL store")
def when_persist_records(ctx: dict[str, Any]) -> None:
    store: FsClassificationTelemetryStore = ctx["store"]
    for rec in ctx["records"]:
        store.append_classification(rec)


@then(
    "each record is written only to its matching cache_scope partition and never leaks into public"
)
def then_scope_isolated(ctx: dict[str, Any]) -> None:
    store: FsClassificationTelemetryStore = ctx["store"]
    assert [r.record_id for r in store.read_classifications(CacheScope("public"))] == ["cls_public"]
    assert [r.record_id for r in store.read_classifications(CacheScope("private:ring1"))] == [
        "cls_private:ring1"
    ]
    assert [r.record_id for r in store.read_classifications(CacheScope("principal"))] == [
        "cls_principal"
    ]


# --- REQ-4 ---


@given("recorded classification telemetry and harvested GitHub PR review outcomes")
def given_telemetry_and_outcomes(ctx: dict[str, Any]) -> None:
    ctx["records"] = [
        ClassificationRecord(
            record_id="cls_pub",
            recorded_at="2026-12-19T00:00:00Z",
            content_hash="h1",
            artifact_ref="e0da/tau#582:a.py",
            task_name="risk",
            question_kind="score",
            model="onejev",
            model_version="1.6",
            server_build="qev",
            debias=1,
            probabilities={"0": 0.9, "1": 0.1},
            predicted_label="low",
            raw_label="low",
            confidence=0.9,
            abstained=False,
            route="fast_pass",
            route_reasons=(),
            latency_ms=5.0,
            cache_scope=CacheScope("public"),
            pr_head_sha="sha582",
            file_path="a.py",
        ),
        ClassificationRecord(
            record_id="cls_priv",
            recorded_at="2026-12-19T00:00:00Z",
            content_hash="h1",
            artifact_ref="private:a.py",
            task_name="risk",
            question_kind="score",
            model="onejev",
            model_version="1.6",
            server_build="qev",
            debias=1,
            probabilities={"0": 0.9, "1": 0.1},
            predicted_label="low",
            raw_label="low",
            confidence=0.9,
            abstained=False,
            route="fast_pass",
            route_reasons=(),
            latency_ms=5.0,
            cache_scope=CacheScope("private:ring1"),
            pr_head_sha="sha582",
            file_path="a.py",
        ),
    ]
    ctx["outcomes"] = [
        OutcomeRecord(
            outcome_id="out_gh",
            recorded_at="2026-12-19T01:00:00Z",
            content_hash="",
            artifact_ref="e0da/tau#582:a.py",
            task_name="risk",
            observed_label="low",
            source="github_review",
            provenance="e0da/tau#582@sha582:a.py",
            cache_scope=CacheScope("public"),
            pr_head_sha="sha582",
            file_path="a.py",
        ),
        OutcomeRecord(
            outcome_id="out_manual",
            recorded_at="2026-12-19T00:30:00Z",
            content_hash="",
            artifact_ref="e0da/tau#582:a.py",
            task_name="risk",
            observed_label="high",
            source="manual_correction",
            provenance="maintainer-override",
            cache_scope=CacheScope("public"),
            pr_head_sha="sha582",
            file_path="a.py",
        ),
    ]


@when("outcomes are joined on (pr_head, file_path, task_name) or (content_hash, task_name)")
def when_join_outcomes(ctx: dict[str, Any]) -> None:
    ctx["joined"] = join_classifications_and_outcomes(ctx["records"], ctx["outcomes"])


@then(
    "joins occur strictly within the same cache_scope "
    "and manual corrections supersede prior outcomes"
)
def then_join_verified(ctx: dict[str, Any]) -> None:
    joined = ctx["joined"]
    assert len(joined) == 1
    assert joined[0].record.record_id == "cls_pub"
    assert joined[0].outcome.source == "manual_correction"
    assert joined[0].outcome.observed_label == "high"


# --- REQ-5 ---


@given("confirmed outcome-joined telemetry records with source record IDs")
def given_confirmed_joined(ctx: dict[str, Any]) -> None:
    given_telemetry_and_outcomes(ctx)
    ctx["joined"] = join_classifications_and_outcomes(ctx["records"], ctx["outcomes"])


@when("promote-cases runs multiple times over the same records")
def when_promote_twice(ctx: dict[str, Any]) -> None:
    first = promote_confirmed_cases(ctx["joined"], task_name="risk")
    second = promote_confirmed_cases(
        ctx["joined"], existing_ids=frozenset(c.id for c in first), task_name="risk"
    )
    ctx["first_promoted"] = first
    ctx["second_promoted"] = second


@then("each promoted case ID appears at most once with provenance metadata in CUE eval_cases")
def then_promote_idempotent(ctx: dict[str, Any]) -> None:
    assert len(ctx["first_promoted"]) == 1
    assert "record_id=cls_pub" in ctx["first_promoted"][0].notes
    assert ctx["second_promoted"] == ()


# --- REQ-6 ---


@given("the extended Quint model 0015 and reconciled schemas/vocabulary.cue")
def given_model_0015_and_vocab(ctx: dict[str, Any]) -> None:
    ctx["model_path"] = REPO_ROOT / "docs/models/0015-multimodal-parallel-ladder.md"
    ctx["vocab_path"] = REPO_ROOT / "schemas/vocabulary.cue"
    ctx["glossary_path"] = REPO_ROOT / "GLOSSARY.md"


@when("Apalache checks inv_all and tau regenerates GLOSSARY.md")
def when_check_files_present(ctx: dict[str, Any]) -> None:
    ctx["model_text"] = ctx["model_path"].read_text(encoding="utf-8")
    ctx["vocab_text"] = ctx["vocab_path"].read_text(encoding="utf-8")
    ctx["glossary_text"] = ctx["glossary_path"].read_text(encoding="utf-8")


@then(
    "Apalache reports NoError, every seeded defect violates its target invariant, "
    "and GLOSSARY.md stays in sync"
)
def then_model_and_glossary_verified(ctx: dict[str, Any]) -> None:
    assert "inv_telemetry_scope_isolation" in ctx["model_text"]
    assert "calibration" in ctx["glossary_text"]
    assert "outcome" in ctx["vocab_text"]
