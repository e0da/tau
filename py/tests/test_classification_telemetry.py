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
    derive_rework_outcomes,
    evaluate_drift,
    is_cosmetic_churn,
    is_test_file_path,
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

    graphql_response: dict[str, Any] = {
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


def test_is_cosmetic_churn_ra_szz_filters() -> None:
    assert is_cosmetic_churn("docs/guide.md", "+hello\n", "feat: update docs") is True
    assert is_cosmetic_churn("py/tau/a.py", "+x = 1\n", "fix(lint): satisfy ruff") is True
    assert is_cosmetic_churn("py/tau/a.py", "+x = 1\n", "fix: typo in PR body") is True
    assert is_cosmetic_churn("py/tau/a.py", "-x=1+2\n+x = 1 + 2\n", "refactor: clean") is True
    assert is_cosmetic_churn("py/tau/a.py", "-# old comment\n+# new comment\n", "chore") is True
    assert (
        is_cosmetic_churn(
            "py/tau/domain/a.py",
            "-if x > 0:\n+if x >= 0:\n",
            "fix: handle zero boundary",
        )
        is False
    )


def test_derive_rework_outcomes_prefix_sha_raszz_miss_and_right_censoring() -> None:
    prs: list[dict[str, Any]] = [
        # PR 10: intra-PR REQUEST_CHANGES at pre_fix_sha, fixed later -> binds to pre_fix_sha
        {
            "number": 10,
            "title": "feat: add parser",
            "state": "MERGED",
            "headRefOid": "post_fix_head_sha",
            "mergeCommit": {"oid": "squashed_merge_sha"},
            "mergedAt": "2026-12-01T00:00:00Z",
            "files": [{"path": "py/tau/domain/parser.py"}],
            "reviews": [
                {
                    "state": "REQUEST_CHANGES",
                    "body": "Blocker: missing bounds check",
                    "submittedAt": "2026-11-30T10:00:00Z",
                    "commit": {"oid": "pre_fix_sha"},
                }
            ],
            "commits": [
                {
                    "oid": "post_fix_head_sha",
                    "committedDate": "2026-11-30T12:00:00Z",
                    "message": "fix: add bounds check",
                }
            ],
        },
        # PR 20: merged clean initially, then fixed by PR 21 (substantive) within 14d
        {
            "number": 20,
            "title": "feat: add cache",
            "state": "MERGED",
            "headRefOid": "pr20_sha",
            "mergedAt": "2026-12-01T00:00:00Z",
            "files": [{"path": "py/tau/domain/cache.py"}],
            "reviews": [],
            "commits": [],
        },
        # PR 21: substantive follow-up fix within 5 days -> flags PR 20
        {
            "number": 21,
            "title": "fix: evict stale cache entries",
            "state": "MERGED",
            "headRefOid": "pr21_sha",
            "mergedAt": "2026-12-06T00:00:00Z",
            "files": [{"path": "py/tau/domain/cache.py", "patch": "-if a:\n+if a and b:\n"}],
            "reviews": [],
            "commits": [],
        },
        # PR 22: cosmetic lint-only follow-up fix -> MUST be filtered out by RA-SZZ
        {
            "number": 22,
            "title": "fix(lint): ruff format",
            "state": "MERGED",
            "headRefOid": "pr22_sha",
            "mergedAt": "2026-12-07T00:00:00Z",
            "files": [{"path": "py/tau/domain/clean_old.py"}],
            "reviews": [],
            "commits": [],
        },
        # PR 30: matured clean PR (age 18d >= 14d) -> emitted as clean low
        {
            "number": 30,
            "title": "feat: matured clean",
            "state": "MERGED",
            "headRefOid": "pr30_sha",
            "mergedAt": "2026-12-01T00:00:00Z",
            "files": [{"path": "py/tau/domain/clean_old.py"}],
            "reviews": [],
            "commits": [],
        },
        # PR 31: unmatured clean PR (age 5d < 14d) -> right-censored, NOT emitted
        {
            "number": 31,
            "title": "feat: recent clean",
            "state": "MERGED",
            "headRefOid": "pr31_sha",
            "mergedAt": "2026-12-14T00:00:00Z",
            "files": [{"path": "py/tau/domain/recent.py"}],
            "reviews": [],
            "commits": [],
        },
        # PR 40: linked from a miss-labelled issue -> linked_miss_issue
        {
            "number": 40,
            "title": "feat: router",
            "state": "MERGED",
            "headRefOid": "pr40_sha",
            "mergedAt": "2026-12-02T00:00:00Z",
            "files": [{"path": "py/tau/domain/router.py"}],
            "reviews": [],
            "commits": [],
        },
    ]
    miss_issues = [
        {
            "number": 99,
            "title": "miss: router edge case",
            "body": "Regressed in #40",
            "createdAt": "2026-12-05T00:00:00Z",
        }
    ]

    outcomes = derive_rework_outcomes(
        prs,
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        miss_issues=miss_issues,
        maturity_days=14,
    )
    by_path_src = {(o.file_path, o.source): o for o in outcomes}

    # 1. Pre-fix SHA binding on post_review_blocker_fix
    blocker = by_path_src[("py/tau/domain/parser.py", "post_review_blocker_fix")]
    assert blocker.observed_label == "high"
    assert blocker.pr_head_sha == "pre_fix_sha"
    assert blocker.pr_head_sha != "post_fix_head_sha"

    # 2. Post-merge fix binds to earlier PR SHA; cosmetic fix(lint) ignored
    post_merge = by_path_src[("py/tau/domain/cache.py", "post_merge_fix_or_revert")]
    assert post_merge.observed_label == "high"
    assert post_merge.pr_head_sha == "pr20_sha"
    assert ("py/tau/domain/clean_old.py", "post_merge_fix_or_revert") not in by_path_src

    # 3. Linked miss issue
    miss = by_path_src[("py/tau/domain/router.py", "linked_miss_issue")]
    assert miss.observed_label == "high"
    assert miss.pr_head_sha == "pr40_sha"

    # 4. Right-censoring: matured clean emitted as low, unmatured skipped
    clean_old = by_path_src[("py/tau/domain/clean_old.py", "github_review")]
    assert clean_old.observed_label == "low"
    assert clean_old.pr_head_sha == "pr30_sha"
    assert all(o.file_path != "py/tau/domain/recent.py" for o in outcomes)


def test_harvest_rework_batched_graphql_and_cue_vet(tmp_path: Path) -> None:
    import json
    from collections.abc import Sequence
    from typing import cast

    from tau.contracts.process import Exit

    graphql_response: dict[str, Any] = {
        "data": {
            "repository": {
                "pullRequests": {
                    "nodes": [
                        {
                            "number": 101,
                            "title": "feat: alpha",
                            "state": "MERGED",
                            "headRefOid": "head101",
                            "mergedAt": "2026-12-01T00:00:00Z",
                            "mergeCommit": {"oid": "merge101"},
                            "files": {"nodes": [{"path": "py/tau/domain/alpha.py"}]},
                            "reviews": {
                                "nodes": [
                                    {
                                        "state": "REQUEST_CHANGES",
                                        "body": "Blocker",
                                        "submittedAt": "2026-11-30T01:00:00Z",
                                        "commit": {"oid": "prefix101"},
                                    }
                                ]
                            },
                            "commits": {
                                "nodes": [
                                    {
                                        "commit": {
                                            "oid": "head101",
                                            "committedDate": "2026-11-30T02:00:00Z",
                                            "messageHeadline": "fix: logic",
                                            "message": "fix: logic",
                                        }
                                    }
                                ]
                            },
                        },
                        {
                            "number": 102,
                            "title": "feat: beta",
                            "state": "MERGED",
                            "headRefOid": "head102",
                            "mergedAt": "2026-12-01T00:00:00Z",
                            "mergeCommit": {"oid": "merge102"},
                            "files": {"nodes": [{"path": "py/tau/domain/beta.py"}]},
                            "reviews": {"nodes": []},
                            "commits": {"nodes": []},
                        },
                        {
                            "number": 103,
                            "title": "fix: beta edge case",
                            "state": "MERGED",
                            "headRefOid": "head103",
                            "mergedAt": "2026-12-05T00:00:00Z",
                            "mergeCommit": {"oid": "merge103"},
                            "files": {"nodes": [{"path": "py/tau/domain/beta.py"}]},
                            "reviews": {"nodes": []},
                            "commits": {"nodes": []},
                        },
                        {
                            "number": 104,
                            "title": "feat: gamma",
                            "state": "MERGED",
                            "headRefOid": "head104",
                            "mergedAt": "2026-12-01T00:00:00Z",
                            "mergeCommit": {"oid": "merge104"},
                            "files": {"nodes": [{"path": "py/tau/domain/gamma.py"}]},
                            "reviews": {"nodes": []},
                            "commits": {"nodes": []},
                        },
                    ]
                },
                "issues": {
                    "nodes": [
                        {
                            "number": 200,
                            "title": "miss: gamma",
                            "body": "Caused by #104",
                            "createdAt": "2026-12-03T00:00:00Z",
                        },
                    ]
                },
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
    outcomes = telemetry_app.harvest_rework(
        "e0da/tau",
        process=cast(Any, _FakeProcess()),
        telemetry=store,
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
    )
    assert len(captured_cmds) == 1
    assert captured_cmds[0][:3] == ("gh", "api", "graphql")
    assert any("createdAt" in arg for arg in captured_cmds[0])
    sources = {o.source for o in outcomes}
    assert {"post_review_blocker_fix", "post_merge_fix_or_revert", "linked_miss_issue"} <= sources

    schema = REPO_ROOT / "schemas/classification_telemetry.cue"
    lines = (tmp_path / "public" / "outcomes.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(outcomes)
    for line in lines:
        vet = subprocess.run(
            ["cue", "vet", "-c", "-d", "#OutcomeRecord", str(schema), "json:", "-"],
            input=line,
            text=True,
            capture_output=True,
            check=False,
        )
        assert vet.returncode == 0, vet.stderr


def test_rework_outcomes_no_false_blocker_on_approved_or_commented() -> None:
    prs: list[dict[str, Any]] = [
        {
            "number": 50,
            "title": "feat: safe",
            "state": "MERGED",
            "headRefOid": "sha50",
            "mergedAt": "2026-12-15T00:00:00Z",
            "files": [{"path": "py/tau/domain/safe.py"}],
            "reviews": [
                {
                    "state": "APPROVED",
                    "body": "LGTM, no blockers found.",
                    "submittedAt": "2026-12-14T10:00:00Z",
                    "commit": {"oid": "pre50"},
                },
                {
                    "state": "COMMENTED",
                    "body": "Zero blockers, minor nit.",
                    "submittedAt": "2026-12-14T11:00:00Z",
                    "commit": {"oid": "pre50"},
                },
            ],
            "commits": [
                {
                    "oid": "sha50",
                    "committedDate": "2026-12-14T12:00:00Z",
                    "message": "fix: nit",
                }
            ],
        }
    ]
    outcomes = derive_rework_outcomes(
        prs,
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        maturity_days=14,
    )
    assert outcomes == ()


def test_rework_outcomes_acausal_timestamps_and_timezone_offsets() -> None:
    prs: list[dict[str, Any]] = [
        {
            "number": 60,
            "title": "feat: tz-check",
            "state": "MERGED",
            "headRefOid": "sha60",
            "mergedAt": "2026-12-15T00:00:00Z",
            "files": [{"path": "py/tau/domain/tz.py"}],
            "reviews": [
                {
                    "state": "REQUEST_CHANGES",
                    "body": "Fix edge case",
                    # 10:00 UTC
                    "submittedAt": "2026-12-14T12:00:00+02:00",
                    "commit": {"oid": "pre60"},
                }
            ],
            "commits": [
                {
                    "oid": "sha60_before",
                    # 09:30 UTC (strictly before review despite later wall-clock string if unparsed)
                    "committedDate": "2026-12-14T09:30:00Z",
                    "message": "fix: earlier",
                },
                {
                    "oid": "sha60_equal",
                    # 10:00 UTC (equal to review, not strictly after)
                    "committedDate": "2026-12-14T10:00:00Z",
                    "message": "fix: equal",
                },
            ],
        }
    ]
    miss_issues: list[dict[str, Any]] = [
        # Missing createdAt -> rejected
        {"number": 601, "title": "miss: no date", "body": "See #60"},
        # Unparseable createdAt -> rejected
        {"number": 602, "title": "miss: bad date", "body": "See #60", "createdAt": "not-a-date"},
        # 2026-12-14T23:30:00Z < 2026-12-15T00:00:00Z (despite +02:00 string sorting after!)
        {
            "number": 603,
            "title": "miss: acausal tz",
            "body": "See #60",
            "createdAt": "2026-12-15T01:30:00+02:00",
        },
        # Equal to mergedAt -> rejected
        {
            "number": 604,
            "title": "miss: equal",
            "body": "See #60",
            "createdAt": "2026-12-15T00:00:00Z",
        },
    ]
    outcomes = derive_rework_outcomes(
        prs,
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        miss_issues=miss_issues,
        maturity_days=14,
    )
    assert outcomes == ()


def test_rework_outcomes_exact_maturity_boundary() -> None:
    prs: list[dict[str, Any]] = [
        {
            "number": 70,
            "title": "feat: exact-14d",
            "state": "MERGED",
            "headRefOid": "sha70",
            "mergedAt": "2026-12-05T00:00:00Z",
            "files": [{"path": "py/tau/domain/exact.py"}],
        },
        {
            "number": 71,
            "title": "feat: 1s-shy",
            "state": "MERGED",
            "headRefOid": "sha71",
            "mergedAt": "2026-12-05T00:00:01Z",
            "files": [{"path": "py/tau/domain/shy.py"}],
        },
    ]
    outcomes = derive_rework_outcomes(
        prs,
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        maturity_days=14,
    )
    assert len(outcomes) == 1
    assert outcomes[0].file_path == "py/tau/domain/exact.py"
    assert outcomes[0].observed_label == "low"
    assert outcomes[0].source == "github_review"


def test_rework_outcomes_precedence_deterministic_across_tiers() -> None:
    # PR 80 triggers:
    # - post_review_blocker_fix (tier 3) on sha80_shared
    # - post_merge_fix_or_revert (tier 2) via PR 81 on sha80_shared
    # - linked_miss_issue (tier 4) via issue 800 on sha80_shared
    pr80: dict[str, Any] = {
        "number": 80,
        "title": "feat: multi-signal",
        "state": "MERGED",
        "headRefOid": "sha80_shared",
        "mergedAt": "2026-12-01T00:00:00Z",
        "files": [{"path": "py/tau/domain/multi.py"}],
        "reviews": [
            {
                "state": "REQUEST_CHANGES",
                "body": "Needs fix",
                "submittedAt": "2026-11-30T10:00:00Z",
                "commit": {"oid": "sha80_shared"},
            }
        ],
        "commits": [
            {
                "oid": "sha80_after",
                "committedDate": "2026-11-30T12:00:00Z",
                "message": "fix: logic",
            }
        ],
    }
    pr81: dict[str, Any] = {
        "number": 81,
        "title": "fix: multi follow-up",
        "state": "MERGED",
        "headRefOid": "sha81",
        "mergedAt": "2026-12-03T00:00:00Z",
        "files": [{"path": "py/tau/domain/multi.py"}],
    }
    miss_issue = {
        "number": 800,
        "title": "miss: multi",
        "body": "Caused by #80",
        "createdAt": "2026-12-04T00:00:00Z",
    }

    # Tier 4 beats 3, 2, 1 regardless of PR input order
    out_fwd = derive_rework_outcomes(
        [pr80, pr81],
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        miss_issues=[miss_issue],
        maturity_days=14,
    )
    out_rev = derive_rework_outcomes(
        [pr81, pr80],
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        miss_issues=[miss_issue],
        maturity_days=14,
    )
    assert out_fwd == out_rev
    multi_records = [o for o in out_fwd if o.pr_head_sha == "sha80_shared"]
    assert len(multi_records) == 1
    assert multi_records[0].source == "linked_miss_issue"

    # Without miss issue: Tier 3 (post_review_blocker_fix) beats Tier 2 (post_merge_fix_or_revert)
    out_no_miss = derive_rework_outcomes(
        [pr80, pr81],
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        maturity_days=14,
    )
    multi_no_miss = [o for o in out_no_miss if o.pr_head_sha == "sha80_shared"]
    assert len(multi_no_miss) == 1
    assert multi_no_miss[0].source == "post_review_blocker_fix"


def test_harvest_rework_null_safe_graphql_nodes(tmp_path: Path) -> None:
    import json
    from collections.abc import Sequence
    from typing import cast

    from tau.contracts.process import Exit

    graphql_response: dict[str, Any] = {
        "data": {
            "repository": {
                "pullRequests": {"nodes": None},
                "issues": {"nodes": [None, "bad-entry"]},
            }
        }
    }

    class _FakeProcess:
        def run(self, argv: Sequence[str], **_kwargs: Any) -> Exit:
            return Exit(
                argv=tuple(argv),
                status=0,
                stdout=json.dumps(graphql_response).encode("utf-8"),
                stderr=b"",
            )

    store = FsClassificationTelemetryStore(tmp_path)
    outcomes = telemetry_app.harvest_rework(
        "e0da/tau",
        process=cast(Any, _FakeProcess()),
        telemetry=store,
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
    )
    assert outcomes == ()


def test_is_test_file_path_patterns() -> None:
    assert is_test_file_path("") is False
    assert is_test_file_path("   ") is False
    assert is_test_file_path("tests/unit/foo.py") is True
    assert is_test_file_path("py/tests/test_classification_telemetry.py") is True
    assert is_test_file_path("pkg/test_helper.py") is True
    assert is_test_file_path("pkg/helper_test.py") is True
    assert is_test_file_path("ex/test/tau/foo_test.exs") is True
    assert is_test_file_path("js/src/app.spec.ts") is True
    assert is_test_file_path("js/src/app.test.tsx") is True
    assert is_test_file_path("py/tau/domain/classification_telemetry.py") is False
    assert is_test_file_path("py/tau/domain/testimony.py") is False


def test_derive_rework_outcomes_no_cochanged_test_blame() -> None:
    prs: list[dict[str, Any]] = [
        # PR 100: original feature PR touching both prod and test
        {
            "number": 100,
            "title": "feat: add widget",
            "state": "MERGED",
            "headRefOid": "pr100_sha",
            "mergedAt": "2026-12-01T00:00:00Z",
            "files": [
                {"path": "py/tau/domain/widget.py"},
                {"path": "py/tests/test_widget.py"},
            ],
            "reviews": [],
            "commits": [],
        },
        # PR 101: mixed prod + regression test fix PR -> MUST blame prod only, NOT co-changed test
        {
            "number": 101,
            "title": "fix: handle empty widget",
            "state": "MERGED",
            "headRefOid": "pr101_sha",
            "mergedAt": "2026-12-04T00:00:00Z",
            "files": [
                {"path": "py/tau/domain/widget.py", "patch": "-return x\n+return x or 0\n"},
                {
                    "path": "py/tests/test_widget.py",
                    "patch": "+def test_empty(): assert widget(None) == 0\n",
                },
            ],
            "reviews": [],
            "commits": [],
        },
        # PR 200: original PR adding a test file
        {
            "number": 200,
            "title": "feat: add flaky test",
            "state": "MERGED",
            "headRefOid": "pr200_sha",
            "mergedAt": "2026-12-01T00:00:00Z",
            "files": [{"path": "py/tests/test_flaky.py"}],
            "reviews": [],
            "commits": [],
        },
        # PR 201: test-only fix PR -> MUST blame the test file as post_merge_fix_or_revert
        {
            "number": 201,
            "title": "fix: deflake test_flaky",
            "state": "MERGED",
            "headRefOid": "pr201_sha",
            "mergedAt": "2026-12-05T00:00:00Z",
            "files": [
                {"path": "py/tests/test_flaky.py", "patch": "-sleep(0.1)\n+wait_ready()\n"},
            ],
            "reviews": [],
            "commits": [],
        },
    ]

    outcomes = derive_rework_outcomes(
        prs,
        repo="e0da/tau",
        cache_scope=CacheScope("public"),
        recorded_at="2026-12-19T00:00:00Z",
        maturity_days=14,
    )
    by_sha_path = {(o.pr_head_sha, o.file_path): o for o in outcomes}

    # Mixed prod+test fix PR blames widget.py, NOT test_widget.py
    prod_out = by_sha_path[("pr100_sha", "py/tau/domain/widget.py")]
    assert prod_out.observed_label == "high"
    assert prod_out.source == "post_merge_fix_or_revert"

    cochanged_test_out = by_sha_path[("pr100_sha", "py/tests/test_widget.py")]
    assert cochanged_test_out.observed_label == "low"
    assert cochanged_test_out.source == "github_review"

    # Test-only fix PR DOES blame test_flaky.py
    flaky_test_out = by_sha_path[("pr200_sha", "py/tests/test_flaky.py")]
    assert flaky_test_out.observed_label == "high"
    assert flaky_test_out.source == "post_merge_fix_or_revert"
