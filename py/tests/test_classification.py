"""Unit tests for declarative classification (#507)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tau.adapters.cache.content_hash_fs import FsContentHashCache
from tau.adapters.classifier.onejev import OneJevClassifierAdapter
from tau.app import classify as classify_app
from tau.contracts.classification import (
    CacheScope,
    ClassificationResult,
    ClassifierUnavailableError,
    CompositionConfig,
    EvalCase,
    LabelSpec,
    LadderRungResult,
    TaskSpec,
)
from tau.domain.classification import (
    decide_classification,
    decide_score,
    hash_text,
    make_cache_key,
    scale_logits_to_probs,
    score_calibration,
    score_confidence,
    validate_cache_scope,
)


def _sample_task(
    *,
    min_confidence: float = 0.80,
    route_threshold: float = 0.85,
    temperature: float = 1.0,
) -> TaskSpec:
    return TaskSpec(
        name="secret-leak-check",
        description="Detect potential credential leaks in diffs",
        labels=(
            LabelSpec(name="violation", description="Contains a leak"),
            LabelSpec(name="clean", description="No leak detected"),
        ),
        composition=CompositionConfig(
            temperature=temperature,
            min_confidence=min_confidence,
            abstain_label="abstain",
            route_threshold=route_threshold,
        ),
        rule_hash="rule-v1",
    )


class _StubClassifier:
    def __init__(self, probs_by_text: dict[str, dict[str, float]], model: str = "stub") -> None:
        self._probs = probs_by_text
        self._model = model
        self.calls: list[str] = []

    def classify(self, task: TaskSpec, text: str) -> ClassificationResult:
        self.calls.append(text)
        return decide_classification(
            task.name,
            self._probs[text],
            task.composition,
            model=self._model,
        )


def test_scale_logits_temperature_and_errors() -> None:
    probs_t1 = scale_logits_to_probs({"violation": 2.0, "clean": 0.0}, temperature=1.0)
    probs_sharp = scale_logits_to_probs({"violation": 2.0, "clean": 0.0}, temperature=0.5)
    probs_flat = scale_logits_to_probs({"violation": 2.0, "clean": 0.0}, temperature=2.0)

    assert pytest.approx(sum(probs_t1.values())) == 1.0
    assert probs_sharp["violation"] > probs_t1["violation"] > probs_flat["violation"]

    with pytest.raises(ValueError, match="temperature"):
        scale_logits_to_probs({"violation": 1.0}, temperature=0.0)
    with pytest.raises(ValueError, match="empty"):
        scale_logits_to_probs({})


def test_abstention_soundness() -> None:
    comp = CompositionConfig(min_confidence=0.80, abstain_label="abstain", route_threshold=0.85)
    confident = decide_classification("t", {"violation": 0.94, "clean": 0.06}, comp)
    assert not confident.abstained
    assert confident.predicted_label == "violation"
    assert not confident.fallback_delegated

    uncertain = decide_classification("t", {"violation": 0.62, "clean": 0.38}, comp)
    assert uncertain.abstained
    assert uncertain.predicted_label == "abstain"
    assert uncertain.fallback_delegated

    with pytest.raises(ValueError, match="empty"):
        decide_classification("t", {}, comp)


def test_fallback_routing_app() -> None:
    task = _sample_task(min_confidence=0.70, route_threshold=0.85)
    primary = _StubClassifier({"diff": {"violation": 0.72, "clean": 0.28}}, model="primary")
    fallback = _StubClassifier({"diff": {"violation": 0.95, "clean": 0.05}}, model="fallback")

    routed = classify_app.run(task, "diff", classifier=primary, fallback=fallback)
    assert routed.fallback_delegated
    assert routed.model == "fallback"
    assert routed.confidence == pytest.approx(0.95)
    assert primary.calls == ["diff"]
    assert fallback.calls == ["diff"]

    no_fallback = classify_app.run(task, "diff", classifier=primary, fallback=None)
    assert no_fallback.fallback_delegated
    assert no_fallback.model == "primary"

    high_primary = _StubClassifier({"diff": {"violation": 0.92, "clean": 0.08}}, model="primary")
    fb_unused = _StubClassifier({}, model="fallback")
    direct = classify_app.run(task, "diff", classifier=high_primary, fallback=fb_unused)
    assert not direct.fallback_delegated
    assert fb_unused.calls == []


def test_calibration_scoring_and_evaluate_fixtures() -> None:
    task = _sample_task(min_confidence=0.80)
    cases = (
        EvalCase(id="1", input_text="leak-1", expected_label="violation"),
        EvalCase(id="2", input_text="clean-1", expected_label="clean"),
        EvalCase(id="3", input_text="uncertain-leak", expected_label="violation"),
        EvalCase(id="4", input_text="false-pos", expected_label="clean"),
    )
    stub = _StubClassifier(
        {
            "leak-1": {"violation": 0.96, "clean": 0.04},
            "clean-1": {"violation": 0.05, "clean": 0.95},
            "uncertain-leak": {"violation": 0.60, "clean": 0.40},
            "false-pos": {"violation": 0.90, "clean": 0.10},
        }
    )
    report = classify_app.eval(task, cases, classifier=stub)
    assert report.true_positives == 1
    assert report.false_positives == 1
    assert report.false_negatives == 1
    assert report.abstained_count == 1
    assert report.precision == pytest.approx(0.5)
    assert report.recall == pytest.approx(0.5)
    assert not report.calibrated

    with pytest.raises(ValueError, match="equal length"):
        score_calibration(task, cases, ())


def test_onejev_adapter_systemone_and_unavailable() -> None:
    task = _sample_task()

    def _post_systemone(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        assert url.endswith("/v1/systemone")
        assert body["state"] == "diff text"
        assert task.name in body["questions"]
        return {
            "model": "oj",
            "answers": {
                task.name: {"probabilities": {"violation": 0.96, "clean": 0.04}},
            },
        }

    adapter = OneJevClassifierAdapter("http://127.0.0.1:8000", post_json=_post_systemone)
    result = classify_app.run(task, "diff text", classifier=adapter)
    assert result.predicted_label == "violation"
    assert not result.abstained
    assert result.confidence == pytest.approx(0.92)

    def _post_down(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        raise ClassifierUnavailableError("connection refused")

    adapter_down = OneJevClassifierAdapter("http://127.0.0.1:8000", post_json=_post_down)
    with pytest.raises(ClassifierUnavailableError):
        classify_app.run(task, "diff text", classifier=adapter_down)


def test_content_hash_cache_scope_isolation(tmp_path: Path) -> None:
    cache = FsContentHashCache(tmp_path / "cache")
    content_hash = hash_text("diff-a")
    pub_key = make_cache_key(content_hash, "rule-1", validate_cache_scope("public"))
    priv_key = make_cache_key(content_hash, "rule-1", validate_cache_scope("private:ring-a"))
    princ_key = make_cache_key(content_hash, "rule-1", validate_cache_scope("principal"))

    stored = LadderRungResult(
        name="secret-check",
        kind="classifier",
        status="passed",
        confidence=0.98,
        predicted_label="clean",
    )
    cache.put(priv_key, stored)

    assert cache.get(pub_key) is None
    assert cache.get(princ_key) is None
    hit = cache.get(priv_key)
    assert hit is not None
    assert hit.cache_hit is True
    assert hit.predicted_label == "clean"

    with pytest.raises(ValueError, match="cache_scope"):
        validate_cache_scope("invalid:scope")
    with pytest.raises(ValueError, match="non-empty"):
        make_cache_key("", "rule-1", CacheScope("public"))


def test_cue_loader_loads_real_scope_hedging_task_and_fixtures() -> None:
    from tau.adapters.classifier.cue_loader import load_task_spec
    from tau.composition import process

    repo_root = Path(__file__).resolve().parents[2]
    task = load_task_spec(
        repo_root / "config" / "classifiers" / "scope_hedging.cue",
        process=process(),
        root=repo_root,
    )
    assert task.name == "scope_hedging"
    assert {label.name for label in task.labels} == {"hedged", "complete"}
    assert task.composition.temperature == pytest.approx(1.0)
    assert task.composition.min_confidence == pytest.approx(0.75)
    assert task.composition.abstain_label == "abstain"
    assert len(task.eval_cases) >= 16
    assert any(c.expected_label == "hedged" for c in task.eval_cases)
    assert any(c.expected_label == "complete" for c in task.eval_cases)


def test_cue_loader_refuses_schema_invalid_task(tmp_path: Path) -> None:
    from tau.adapters.classifier.cue_loader import CueValidationError, load_task_spec
    from tau.composition import process

    repo_root = Path(__file__).resolve().parents[2]
    bad = tmp_path / "bad_task.cue"
    bad.write_text(
        'name: "bad"\ndescription: "x"\nunknown_field: 123\n'
        'labels: [{name: "a", description: "b"}]\ncomposition: {}\n',
        encoding="utf-8",
    )
    with pytest.raises(CueValidationError, match="schema validation"):
        load_task_spec(
            bad,
            process=process(),
            schema_path=repo_root / "schemas" / "classification.cue",
            root=repo_root,
        )


def _flide_score_confidence(probs: list[float]) -> float:
    k = len(probs)
    if k == 1:
        return 1.0
    mode = max(range(k), key=lambda idx: probs[idx])
    mad = sum(probs[idx] * abs(idx - mode) for idx in range(k))
    center = (k - 1) / 2.0
    uniform_mad = sum(abs(idx - center) for idx in range(k)) / k
    return max(0.0, min(1.0, 1.0 - mad / uniform_mad))


def test_score_confidence_center_mad_symmetry_and_flide_parity() -> None:
    left = {"0": 0.8, "1": 0.2, "2": 0.0, "3": 0.0}
    right = {"0": 0.0, "1": 0.0, "2": 0.2, "3": 0.8}
    assert score_confidence(left) == pytest.approx(0.80, abs=1e-9)
    assert score_confidence(right) == pytest.approx(0.80, abs=1e-9)
    assert score_confidence(left) == pytest.approx(score_confidence(right), abs=1e-9)

    samples = [
        [1.0],
        [0.7, 0.3],
        [0.1, 0.7, 0.2],
        [0.8, 0.2, 0.0, 0.0],
        [0.1, 0.5, 0.3, 0.1],
        [0.05, 0.10, 0.60, 0.20, 0.05],
    ]
    for vec in samples:
        prob_map = {str(i): p for i, p in enumerate(vec)}
        assert score_confidence(prob_map) == pytest.approx(_flide_score_confidence(vec), abs=1e-9)


def test_decide_score_parses_concise_level_name_before_colon() -> None:
    comp = CompositionConfig(min_confidence=0.60, abstain_label="abstain", route_threshold=0.75)
    legend = {
        "0": "low: docs, comments, or tests only",
        "1": "moderate: localized refactor or non-critical logic",
        "2": "high: core domain invariant or gate change",
        "3": "critical: auth, secrets, or shell execution",
    }
    res = decide_score(
        "risk",
        {"0": 0.8, "1": 0.2, "2": 0.0, "3": 0.0},
        comp,
        legend=legend,
    )
    assert not res.abstained
    assert res.predicted_label == "low"
    assert res.raw_label == "low"
    assert res.expected_score == pytest.approx(0.20)
    assert res.confidence == pytest.approx(0.80, abs=1e-9)
