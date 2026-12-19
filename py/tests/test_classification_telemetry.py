"""Unit and integration tests for scope-isolated classification telemetry (#596)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from tau.adapters.cache.content_hash_fs import FsContentHashCache
from tau.adapters.classification_telemetry.fs import (
    FsClassificationTelemetryStore,
    load_telemetry_config,
)
from tau.adapters.classifier.onejev import OneJevClassifierAdapter
from tau.app import classify as classify_app
from tau.app.classify import telemetry as telemetry_app
from tau.app.gate import ladder as ladder_app
from tau.composition import process as build_process
from tau.contracts.classification import (
    CacheScope,
    ClassificationResult,
    CompositionConfig,
    GateRuleSpec,
    LabelSpec,
    LadderRungResult,
    TaskSpec,
)
from tau.contracts.classification_telemetry import ClassificationRecord, OutcomeRecord
from tau.domain.classification import hash_text, make_cache_key
from tau.domain.classification_telemetry import (
    calibrate_from_joined,
    derive_github_pr_outcomes,
    evaluate_drift,
    join_classifications_and_outcomes,
    promote_confirmed_cases,
    scope_storage_subpath,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_record(  # noqa: PLR0913
    *,
    record_id: str = "cls_1",
    content_hash: str = "abc123",
    task_name: str = "risk",
    model: str = "onejev-9b",
    predicted_label: str = "low",
    raw_label: str = "low",
    confidence: float = 0.80,
    probabilities: dict[str, float] | None = None,
    abstained: bool = False,
    cache_scope: str = "public",
    recorded_at: str = "2026-12-19T00:00:00Z",
    pr_head_sha: str | None = None,
    file_path: str | None = None,
) -> ClassificationRecord:
    return ClassificationRecord(
        record_id=record_id,
        recorded_at=recorded_at,
        content_hash=content_hash,
        artifact_ref=f"e0da/tau#582:{file_path or 'a.py'}",
        task_name=task_name,
        question_kind="score",
        model=model,
        model_version="1.6",
        server_build="qev-1",
        debias=1,
        probabilities=probabilities if probabilities is not None else {"0": 0.9, "1": 0.1},
        predicted_label=predicted_label,
        raw_label=raw_label,
        confidence=confidence,
        abstained=abstained,
        route="fast_pass",
        route_reasons=(),
        latency_ms=12.5,
        cache_scope=CacheScope(cache_scope),
        expected_score=0.1,
        pr_head_sha=pr_head_sha,
        file_path=file_path,
    )


def _make_outcome(  # noqa: PLR0913
    *,
    outcome_id: str = "out_1",
    content_hash: str = "abc123",
    task_name: str = "risk",
    observed_label: str = "low",
    source: str = "github_review",
    cache_scope: str = "public",
    recorded_at: str = "2026-12-19T01:00:00Z",
    pr_head_sha: str | None = None,
    file_path: str | None = None,
) -> OutcomeRecord:
    return OutcomeRecord(
        outcome_id=outcome_id,
        recorded_at=recorded_at,
        content_hash=content_hash,
        artifact_ref="e0da/tau#582:a.py",
        task_name=task_name,
        observed_label=observed_label,
        source=source,  # type: ignore[arg-type]
        provenance="e0da/tau#582@sha1:a.py",
        cache_scope=CacheScope(cache_scope),
        pr_head_sha=pr_head_sha,
        file_path=file_path,
    )


def test_scope_storage_subpath_and_rejection() -> None:
    assert scope_storage_subpath(CacheScope("public")) == ("public",)
    assert scope_storage_subpath(CacheScope("principal")) == ("principal",)
    assert scope_storage_subpath(CacheScope("private:alpha-1")) == ("private", "alpha-1")
    with pytest.raises(ValueError, match="invalid cache_scope"):
        scope_storage_subpath(CacheScope("private:../escape"))
    with pytest.raises(ValueError, match="invalid cache_scope"):
        scope_storage_subpath(CacheScope("invalid"))


def test_cue_loader_validates_production_default_config() -> None:
    cfg = load_telemetry_config(
        REPO_ROOT / "config/telemetry/default.cue",
        process=build_process(),
        root=REPO_ROOT,
    )
    assert cfg.default_cache_scope == CacheScope("public")
    assert cfg.min_calibration_samples == 20
    assert cfg.drift_agreement_floor == pytest.approx(0.85)
    assert cfg.drift_abstention_delta_max == pytest.approx(0.15)
    assert cfg.enabled is True


def test_fs_store_scope_isolation_and_cue_vet(tmp_path: Path) -> None:
    store = FsClassificationTelemetryStore(state_dir=tmp_path)
    pub_rec = _make_record(record_id="cls_pub", cache_scope="public")
    priv_rec = _make_record(record_id="cls_priv", cache_scope="private:ring1")
    prin_rec = _make_record(record_id="cls_prin", cache_scope="principal")
    store.append_classification(pub_rec)
    store.append_classification(priv_rec)
    store.append_classification(prin_rec)

    pub_out = _make_outcome(outcome_id="out_pub", cache_scope="public")
    store.append_outcome(pub_out)

    assert [r.record_id for r in store.read_classifications(CacheScope("public"))] == ["cls_pub"]
    assert [r.record_id for r in store.read_classifications(CacheScope("private:ring1"))] == [
        "cls_priv"
    ]
    assert [r.record_id for r in store.read_classifications(CacheScope("principal"))] == [
        "cls_prin"
    ]
    assert store.read_outcomes(CacheScope("private:ring1")) == ()

    schema = REPO_ROOT / "schemas/classification_telemetry.cue"
    cls_line = (tmp_path / "public" / "classifications.jsonl").read_text(encoding="utf-8").strip()
    vet_cls = subprocess.run(
        ["cue", "vet", "-c", "-d", "#ClassificationRecord", str(schema), "json:", "-"],
        input=cls_line,
        text=True,
        capture_output=True,
        check=False,
    )
    assert vet_cls.returncode == 0, vet_cls.stderr

    out_line = (tmp_path / "public" / "outcomes.jsonl").read_text(encoding="utf-8").strip()
    vet_out = subprocess.run(
        ["cue", "vet", "-c", "-d", "#OutcomeRecord", str(schema), "json:", "-"],
        input=out_line,
        text=True,
        capture_output=True,
        check=False,
    )
    assert vet_out.returncode == 0, vet_out.stderr


def test_join_scope_isolation_and_manual_override() -> None:
    pub_rec = _make_record(
        record_id="cls_1",
        content_hash="h1",
        cache_scope="public",
        pr_head_sha="sha1",
        file_path="src/a.py",
    )
    priv_rec = _make_record(
        record_id="cls_2",
        content_hash="h1",
        cache_scope="private:ring1",
        pr_head_sha="sha1",
        file_path="src/a.py",
    )
    auto_out = _make_outcome(
        outcome_id="out_auto",
        content_hash="",
        observed_label="low",
        source="github_review",
        cache_scope="public",
        pr_head_sha="sha1",
        file_path="src/a.py",
    )
    manual_out = _make_outcome(
        outcome_id="out_manual",
        content_hash="",
        observed_label="high",
        source="manual_correction",
        cache_scope="public",
        recorded_at="2026-12-19T00:30:00Z",
        pr_head_sha="sha1",
        file_path="src/a.py",
    )
    joined = join_classifications_and_outcomes([pub_rec, priv_rec], [auto_out, manual_out])
    assert len(joined) == 1
    assert joined[0].record.record_id == "cls_1"
    assert joined[0].outcome.outcome_id == "out_manual"
    assert joined[0].outcome.observed_label == "high"
    assert joined[0].join_key == "pr_head_file"


def test_promote_confirmed_cases_idempotent() -> None:
    rec = _make_record(record_id="cls_1", content_hash="h1", task_name="needs_test")
    out = _make_outcome(
        outcome_id="out_1", content_hash="h1", task_name="needs_test", observed_label="yes"
    )
    joined = join_classifications_and_outcomes([rec, rec], [out])
    first = promote_confirmed_cases(joined, task_name="needs_test")
    assert len(first) == 1
    assert "record_id=cls_1" in first[0].notes
    assert "outcome_id=out_1" in first[0].notes
    assert 'expected_label: "yes"' in first[0].cue_snippet

    second = promote_confirmed_cases(
        joined, existing_ids=frozenset({first[0].id}), task_name="needs_test"
    )
    assert second == ()


def test_calibrate_from_joined_guards_n_lt_20_and_sweeps_at_n_ge_20() -> None:
    small_joined = join_classifications_and_outcomes(
        [_make_record(record_id=f"c{i}", content_hash=f"h{i}") for i in range(5)],
        [_make_outcome(outcome_id=f"o{i}", content_hash=f"h{i}") for i in range(5)],
    )
    small_rec = calibrate_from_joined(small_joined, task_name="risk", min_samples=20)
    assert small_rec.sufficient_data is False
    assert small_rec.sample_count == 5
    assert small_rec.recommended_min_confidence is None
    assert "5 < 20" in small_rec.reason
    # True-probability Brier uses max(probs)=0.9 (not rescaled confidence=0.8): (0.9 - 1.0)^2 = 0.01
    assert small_rec.brier_score == pytest.approx(0.01)

    records = [
        _make_record(
            record_id=f"c{i}",
            content_hash=f"h{i}",
            confidence=0.85,
            raw_label="low",
            predicted_label="low",
            probabilities={"0": 0.9, "1": 0.1},
        )
        for i in range(20)
    ]
    outcomes = [
        _make_outcome(outcome_id=f"o{i}", content_hash=f"h{i}", observed_label="low")
        for i in range(20)
    ]
    full_rec = calibrate_from_joined(
        join_classifications_and_outcomes(records, outcomes), task_name="risk", min_samples=20
    )
    assert full_rec.sufficient_data is True
    assert full_rec.recommended_min_confidence == pytest.approx(0.50)
    assert full_rec.selective_precision == pytest.approx(1.0)


def test_evaluate_drift_below_and_above_min_samples() -> None:
    base_small = [_make_record(record_id="b0", content_hash="h0", model="m1")]
    cand_small = [
        _make_record(record_id="c0", content_hash="h0", model="m2", predicted_label="high")
    ]
    small = evaluate_drift(base_small, cand_small, task_name="risk", min_samples=20)
    assert small.sufficient_data is False
    assert small.drifted is False
    assert "insufficient shared samples" in small.reasons[0]

    base_20 = [
        _make_record(record_id=f"b{i}", content_hash=f"h{i}", model="m1", predicted_label="low")
        for i in range(20)
    ]
    cand_20 = [
        _make_record(
            record_id=f"c{i}",
            content_hash=f"h{i}",
            model="m2",
            predicted_label="high" if i < 10 else "low",
            raw_label="high" if i < 10 else "low",
            abstained=i < 10,
        )
        for i in range(20)
    ]
    outcomes_20 = [
        _make_outcome(outcome_id=f"o{i}", content_hash=f"h{i}", observed_label="low")
        for i in range(20)
    ]
    report = evaluate_drift(
        base_20,
        cand_20,
        task_name="risk",
        baseline_outcomes=outcomes_20,
        candidate_outcomes=outcomes_20,
        min_samples=20,
    )
    assert report.sufficient_data is True
    assert report.drifted is True
    assert report.low_power is True
    assert report.power_warning is not None
    assert "n < 50" in report.power_warning or "< 50" in report.power_warning
    assert report.agreement_rate == pytest.approx(0.5)
    assert report.abstention_delta == pytest.approx(0.5)
    assert report.accuracy_delta == pytest.approx(-0.5)
    assert report.ece_delta is not None


def test_evaluate_drift_low_power_thresholds() -> None:
    base_19 = [
        _make_record(record_id=f"b{i}", content_hash=f"h{i}", model="m1", predicted_label="low")
        for i in range(19)
    ]
    cand_19 = [
        _make_record(record_id=f"c{i}", content_hash=f"h{i}", model="m2", predicted_label="low")
        for i in range(19)
    ]
    under_floor = evaluate_drift(base_19, cand_19, task_name="risk", min_samples=20)
    assert under_floor.sufficient_data is False
    assert under_floor.low_power is False
    assert under_floor.power_warning is None

    base_30 = [
        _make_record(record_id=f"b{i}", content_hash=f"h{i}", model="m1", predicted_label="low")
        for i in range(30)
    ]
    cand_30 = [
        _make_record(record_id=f"c{i}", content_hash=f"h{i}", model="m2", predicted_label="low")
        for i in range(30)
    ]
    mid_power = evaluate_drift(base_30, cand_30, task_name="risk", min_samples=20)
    assert mid_power.sufficient_data is True
    assert mid_power.drifted is False
    assert mid_power.low_power is True
    assert mid_power.power_warning is not None
    assert "low statistical power" in mid_power.power_warning
    assert "50" in mid_power.power_warning

    base_50 = [
        _make_record(record_id=f"b{i}", content_hash=f"h{i}", model="m1", predicted_label="low")
        for i in range(50)
    ]
    cand_50 = [
        _make_record(record_id=f"c{i}", content_hash=f"h{i}", model="m2", predicted_label="low")
        for i in range(50)
    ]
    full_power = evaluate_drift(base_50, cand_50, task_name="risk", min_samples=20)
    assert full_power.sufficient_data is True
    assert full_power.drifted is False
    assert full_power.low_power is False
    assert full_power.power_warning is None


def test_derive_github_pr_outcomes() -> None:
    payload: dict[str, Any] = {
        "headRefOid": "deadbeef",
        "state": "MERGED",
        "files": [{"path": "py/tau/a.py"}, {"path": "py/tests/test_a.py"}, {"path": "README.md"}],
        "reviews": [{"submittedAt": "2026-12-19T00:00:00Z"}],
        "commits": [{"committedDate": "2026-12-18T23:00:00Z"}],
        "reviewThreads": {
            "nodes": [
                {
                    "path": "py/tau/a.py",
                    "comments": {"nodes": [{"body": "Please add unit tests for this branch"}]},
                }
            ]
        },
    }
    outcomes = derive_github_pr_outcomes(
        payload,
        repo="e0da/tau",
        pr_number=582,
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T02:00:00Z",
    )
    by_key = {(o.file_path, o.task_name): o for o in outcomes}
    assert by_key[("py/tau/a.py", "needs_test")].observed_label == "yes"
    assert by_key[("py/tau/a.py", "risk")].observed_label == "high"
    assert by_key[("py/tests/test_a.py", "needs_test")].observed_label == "no"
    assert by_key[("py/tests/test_a.py", "risk")].observed_label == "low"
    assert by_key[("README.md", "needs_test")].observed_label == "no"


def test_automatic_telemetry_in_classify_run_pr_and_ladder(tmp_path: Path) -> None:
    store = FsClassificationTelemetryStore(state_dir=tmp_path)
    task = TaskSpec(
        name="needs_test",
        description="Needs test?",
        kind="noul",
        labels=(LabelSpec("yes", "yes"), LabelSpec("no", "no")),
        composition=CompositionConfig(min_confidence=0.60, route_threshold=0.70),
    )

    class _StubClassifier:
        def check_model_identity(self, expected_model: str | None = None) -> str:
            return expected_model or "onejev-9b"

        def classify(self, task: TaskSpec, text: str) -> ClassificationResult:
            return ClassificationResult(
                task_name=task.name,
                predicted_label="yes",
                confidence=0.9,
                abstained=False,
                probabilities={"yes": 0.9, "no": 0.1},
                model="onejev-9b",
                raw_label="yes",
                kind="noul",
                p_yes=0.9,
            )

        def classify_bundle(
            self, state: str | dict[str, Any], tasks: Any, **kwargs: Any
        ) -> tuple[ClassificationResult, ...]:
            return tuple(self.classify(t, str(state)) for t in tasks)

    stub = _StubClassifier()
    classify_app.run(task, "hello", classifier=stub, telemetry=store)
    diff = "diff --git a/src/x.py b/src/x.py\n--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-a\n+b\n"
    classify_app.pr(
        diff,
        pr_ref="e0da/tau#582",
        classifier=stub,
        tasks=(task,),
        telemetry=store,
        pr_head_sha="sha582",
    )
    ladder_app.run(
        "sha582",
        diff,
        config=ladder_app.LadderRunConfig(classifier_rules=(GateRuleSpec(name="r1", task=task),)),
        classifier=stub,
        telemetry=store,
    )
    records = store.read_classifications(CacheScope("public"))
    assert len(records) == 3
    assert any(r.pr_head_sha == "sha582" and r.file_path == "src/x.py" for r in records)

    manual = telemetry_app.record(
        hash_text("hello"),
        "needs_test",
        "yes",
        "manual-check",
        telemetry=store,
    )
    assert manual.source == "manual_correction"
    joined = telemetry_app.join(telemetry=store, task_name="needs_test")
    assert len(joined) == 1


def test_cache_key_model_quant_build_invalidation_and_probabilities(tmp_path: Path) -> None:
    cache = FsContentHashCache(tmp_path)
    k1 = make_cache_key(
        "c1", "r1", CacheScope("public"), model="m1", quant="Q8_0", server_build="b1"
    )
    k2 = make_cache_key(
        "c1", "r1", CacheScope("public"), model="m1", quant="Q4_K_M", server_build="b1"
    )
    rung = LadderRungResult(
        name="risk",
        kind="classifier",
        status="passed",
        confidence=0.85,
        predicted_label="low",
        probabilities={"0": 0.9, "1": 0.1},
        p_yes=0.9,
        expected_score=0.1,
    )
    cache.put(k1, rung)
    hit = cache.get(k1)
    assert hit is not None
    assert hit.probabilities == {"0": 0.9, "1": 0.1}
    assert hit.p_yes == pytest.approx(0.9)
    assert hit.expected_score == pytest.approx(0.1)
    assert cache.get(k2) is None


def test_onejev_debias_query_param() -> None:
    seen_urls: list[str] = []

    def _fake_post(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        seen_urls.append(url)
        return {"model": "onejev", "answers": {"t": {"noul": 0.9}}}

    adapter = OneJevClassifierAdapter(debias=3, post_json=_fake_post)
    task = TaskSpec(name="t", description="d", kind="noul")
    res = adapter.classify(task, "text")
    assert res.predicted_label == "yes"
    assert seen_urls == ["http://127.0.0.1:8000/v1/systemone?debias=3"]

    with pytest.raises(ValueError, match="debias must be >= 1"):
        OneJevClassifierAdapter(debias=0)


def test_domain_edge_cases_for_high_branch_coverage() -> None:
    # Empty calibration & no-threshold-meets-bars at n>=20
    empty_cal = calibrate_from_joined((), task_name="risk", min_samples=20)
    assert empty_cal.sample_count == 0
    assert empty_cal.ece == 0.0

    wrong_records = [
        _make_record(
            record_id=f"w{i}",
            content_hash=f"wh{i}",
            confidence=0.9,
            raw_label="high",
            predicted_label="high",
            probabilities={},
        )
        for i in range(20)
    ]
    wrong_outcomes = [
        _make_outcome(outcome_id=f"wo{i}", content_hash=f"wh{i}", observed_label="low")
        for i in range(20)
    ]
    no_thresh = calibrate_from_joined(
        join_classifications_and_outcomes(wrong_records, wrong_outcomes),
        task_name="risk",
        min_samples=20,
    )
    assert no_thresh.sufficient_data is True
    assert no_thresh.recommended_min_confidence is None
    assert "no threshold" in no_thresh.reason

    # Zero shared drift & task filter
    zero_drift = evaluate_drift((), (), task_name="risk", min_samples=20)
    assert zero_drift.shared_count == 0
    assert zero_drift.sufficient_data is False

    # derive_github_pr_outcomes edge cases:
    # empty files, open PR with post-review commit & list threads
    assert (
        derive_github_pr_outcomes(
            {"files": []},
            repo="e0da/tau",
            pr_number=1,
            cache_scope=CacheScope("public"),
            recorded_at="2026-12-19T00:00:00Z",
        )
        == ()
    )
    open_payload: dict[str, Any] = {
        "headRefOid": "abc",
        "state": "OPEN",
        "files": ["src/only_code.py"],
        "reviews": [{"submittedAt": "2026-12-19T00:00:00Z"}],
        "commits": [{"committedDate": "2026-12-19T01:00:00Z"}],
        "reviewThreads": [
            {"path": "src/only_code.py", "comments": [{"body": "risky change"}]},
        ],
    }
    open_outcomes = derive_github_pr_outcomes(
        open_payload,
        repo="e0da/tau",
        pr_number=2,
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T02:00:00Z",
    )
    assert len(open_outcomes) == 1
    assert open_outcomes[0].source == "github_post_review_diff"
    assert open_outcomes[0].observed_label == "high"


def test_harvest_graphql_review_threads(tmp_path: Path) -> None:
    import json
    from collections.abc import Sequence
    from typing import cast

    from tau.adapters.classification_telemetry.fs import (
        FsClassificationTelemetryStore,
    )
    from tau.app.classify.telemetry import harvest
    from tau.contracts.process import Exit

    graphql_response = {
        "data": {
            "repository": {
                "pullRequest": {
                    "headRefOid": "deadbeef",
                    "state": "MERGED",
                    "files": {"nodes": [{"path": "py/tau/app/foo.py"}, {"path": "docs/readme.md"}]},
                    "reviews": {"nodes": [{"submittedAt": "2026-12-19T01:00:00Z"}]},
                    "commits": {"nodes": [{"commit": {"committedDate": "2026-12-19T02:00:00Z"}}]},
                    "reviewThreads": {
                        "nodes": [
                            {
                                "path": "py/tau/app/foo.py",
                                "isResolved": False,
                                "comments": {
                                    "nodes": [{"body": "Please add a unit test for this branch."}]
                                },
                            }
                        ]
                    },
                }
            }
        }
    }

    captured_cmds: list[tuple[str, ...]] = []

    class _FakeProcess:
        def run(self, argv: Sequence[str], **_kwargs: Any) -> Exit:
            captured_cmds.append(tuple(argv))
            return Exit(
                argv=tuple(argv),
                status=0,
                stdout=json.dumps(graphql_response).encode("utf-8"),
                stderr=b"",
            )

    store = FsClassificationTelemetryStore(tmp_path)
    outcomes = harvest(
        "e0da/tau",
        600,
        process=cast(Any, _FakeProcess()),
        telemetry=store,
        cache_scope=CacheScope("public"),
    )
    assert len(captured_cmds) == 1
    assert captured_cmds[0][:3] == ("gh", "api", "graphql")
    assert any("reviewThreads(first: 100)" in arg for arg in captured_cmds[0])
    by_key = {(o.file_path, o.task_name): o for o in outcomes}
    assert by_key[("py/tau/app/foo.py", "needs_test")].observed_label == "yes"
    assert by_key[("py/tau/app/foo.py", "needs_test")].source == "github_review"
    assert by_key[("py/tau/app/foo.py", "risk")].observed_label == "high"
    assert by_key[("py/tau/app/foo.py", "risk")].source == "github_post_review_diff"
    assert by_key[("docs/readme.md", "needs_test")].observed_label == "no"
    assert len(store.read_outcomes(CacheScope("public"))) == len(outcomes)
