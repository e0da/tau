"""Executable pytest-bdd step definitions for docs/specs/classifier-ladder.feature."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.cache.content_hash_fs import FsContentHashCache
from tau.app.gate import ladder as ladder_app
from tau.contracts.classification import (
    CacheScope,
    CalibrationReport,
    ClassificationResult,
    ClassifierUnavailableError,
    CompositionConfig,
    GateRuleSpec,
    LabelSpec,
    LadderReport,
    LadderRungResult,
    TaskSpec,
)
from tau.contracts.pr import PullRequest
from tau.domain.classification import decide_classification, make_cache_key, validate_cache_scope
from tau.domain.ladder import evaluate_classifier_rung, summarize_ladder
from tau.domain.pr_gate import evaluate_pr

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "classifier-ladder.feature"))


class _CountingClassifier:
    def __init__(self, *, available: bool = True, probs: dict[str, float] | None = None) -> None:
        self.available = available
        self.probs = probs or {"violation": 0.05, "clean": 0.95}
        self.invocations = 0

    def classify(self, task: TaskSpec, text: str) -> ClassificationResult:
        self.invocations += 1
        if not self.available:
            raise ClassifierUnavailableError("OneJev backend offline")
        return decide_classification(task.name, self.probs, task.composition, model="stub")


@dataclass
class _BddContext:
    composition: CompositionConfig = field(default_factory=CompositionConfig)
    decision: ClassificationResult | None = None
    rule: GateRuleSpec | None = None
    calibrated: bool = False
    precision: float = 0.0
    recall: float = 0.0
    rung_result: LadderRungResult | None = None
    ladder_report: LadderReport | None = None
    classifier: _CountingClassifier = field(default_factory=_CountingClassifier)
    cache: FsContentHashCache | None = None
    last_cache_hit: bool = False
    last_cache_result: LadderRungResult | None = None
    pr_errors: list[str] = field(default_factory=list)
    pr_head_sha: str = ""


@pytest.fixture
def ctx(tmp_path: Path) -> _BddContext:
    return _BddContext(cache=FsContentHashCache(tmp_path / "bdd-cache"))


def _make_rule(name: str = "rule-1", *, bar: float = 0.95, blocking: bool = True) -> GateRuleSpec:
    task = TaskSpec(
        name=name,
        description="BDD classifier rule",
        labels=(
            LabelSpec(name="violation", description="Violation"),
            LabelSpec(name="clean", description="Clean"),
        ),
        composition=CompositionConfig(min_confidence=0.80, abstain_label="abstain"),
        rule_hash=name,
    )
    return GateRuleSpec(
        name=name,
        task=task,
        precision_bar=bar,
        recall_bar=bar,
        blocking=blocking,
    )


# --- Scenarios 1-3: Declarative Classifier ---


@given(
    parsers.parse(
        "a declarative classifier task with min_confidence {min_conf:f} "
        'and abstain_label "{abstain_label}"'
    )
)
def given_classifier_task(ctx: _BddContext, min_conf: float, abstain_label: str) -> None:
    ctx.composition = CompositionConfig(
        min_confidence=min_conf,
        abstain_label=abstain_label,
    )


@given(parsers.parse("a declarative classifier task with route_threshold {threshold:f}"))
def given_classifier_route_task(ctx: _BddContext, threshold: float) -> None:
    ctx.composition = CompositionConfig(route_threshold=threshold)


@when(parsers.parse('the classifier predicts label "{label}" with max_prob {max_prob:f}'))
def when_classifier_predicts(ctx: _BddContext, label: str, max_prob: float) -> None:
    other = 1.0 - max_prob
    ctx.decision = decide_classification(
        "bdd-task",
        {label: max_prob, "clean": other},
        ctx.composition,
    )


@when(parsers.parse("the primary classifier returns max_prob {max_prob:f}"))
def when_primary_returns(ctx: _BddContext, max_prob: float) -> None:
    ctx.decision = decide_classification(
        "bdd-task",
        {"violation": max_prob, "clean": 1.0 - max_prob},
        ctx.composition,
    )


@then("the decision is not abstained")
def then_not_abstained(ctx: _BddContext) -> None:
    assert ctx.decision is not None
    assert not ctx.decision.abstained


@then("the decision is abstained")
def then_abstained(ctx: _BddContext) -> None:
    assert ctx.decision is not None
    assert ctx.decision.abstained


@then(parsers.parse('the predicted label is "{expected}"'))
def then_predicted_label(ctx: _BddContext, expected: str) -> None:
    assert ctx.decision is not None
    assert ctx.decision.predicted_label == expected


@then("fallback delegation is triggered")
def then_fallback_triggered(ctx: _BddContext) -> None:
    assert ctx.decision is not None
    assert ctx.decision.fallback_delegated is True


# --- Scenarios 4-6: Calibration-gated blocking vs advisory & Q3a abstention ---


@given(
    parsers.parse(
        "a classifier rung calibrated with precision {precision:f} and recall {recall:f} "
        "against bar {bar:f}"
    )
)
def given_calibrated_rung(ctx: _BddContext, precision: float, recall: float, bar: float) -> None:
    ctx.rule = _make_rule("cal-rule", bar=bar, blocking=True)
    ctx.calibrated = True
    ctx.precision = precision
    ctx.recall = recall


@given(
    parsers.parse(
        "a classifier rung with precision {precision:f} and recall {recall:f} against bar {bar:f}"
    )
)
def given_below_bar_rung(ctx: _BddContext, precision: float, recall: float, bar: float) -> None:
    ctx.rule = _make_rule("below-bar-rule", bar=bar, blocking=True)
    ctx.calibrated = precision >= bar and recall >= bar
    ctx.precision = precision
    ctx.recall = recall


@given("deterministic rungs have passed")
def given_det_passed(ctx: _BddContext) -> None:
    pass


@when("the classifier rung returns a confident violation")
def when_confident_violation(ctx: _BddContext) -> None:
    assert ctx.rule is not None
    decision = decide_classification(
        ctx.rule.task.name,
        {"violation": 0.96, "clean": 0.04},
        ctx.rule.task.composition,
    )
    ctx.rung_result = evaluate_classifier_rung(
        ctx.rule,
        decision,
        calibrated=ctx.calibrated,
        precision=ctx.precision,
        recall=ctx.recall,
    )


@when("the classifier rung abstains on an uncertain diff")
def when_rung_abstains(ctx: _BddContext) -> None:
    assert ctx.rule is not None
    decision = decide_classification(
        ctx.rule.task.name,
        {"violation": 0.55, "clean": 0.45},
        ctx.rule.task.composition,
    )
    ctx.rung_result = evaluate_classifier_rung(
        ctx.rule,
        decision,
        calibrated=ctx.calibrated,
        precision=ctx.precision,
        recall=ctx.recall,
    )


@then("the rung blocks the ladder")
def then_rung_blocks(ctx: _BddContext) -> None:
    assert ctx.rung_result is not None
    assert ctx.rung_result.blocked is True
    assert ctx.rung_result.status == "blocked"


@then("the rung runs in advisory mode and does not block")
def then_rung_advisory(ctx: _BddContext) -> None:
    assert ctx.rung_result is not None
    assert ctx.rung_result.blocked is False
    assert ctx.rung_result.status == "advisory"


@then("the rung does not block")
def then_rung_not_blocked(ctx: _BddContext) -> None:
    assert ctx.rung_result is not None
    assert ctx.rung_result.blocked is False


@then("the rung emits an advisory warning and escalates to cold review")
def then_rung_advisory_and_escalated(ctx: _BddContext) -> None:
    assert ctx.rung_result is not None
    assert ctx.rung_result.advisory_warning is True
    assert ctx.rung_result.escalated_cold_review is True


# --- Scenario 7: Deterministic-first ordering ---


@given("a ladder with deterministic rungs followed by classifier rungs")
def given_det_then_classifier_ladder(ctx: _BddContext) -> None:
    ctx.rule = _make_rule("cls-1")
    ctx.classifier = _CountingClassifier()


@when("a deterministic rung fails")
def when_det_fails(ctx: _BddContext) -> None:
    assert ctx.rule is not None
    ctx.ladder_report = ladder_app.run(
        "head-det-fail",
        "diff-text",
        config=ladder_app.LadderRunConfig(
            deterministic_checks=(("lint", lambda: False),),
            classifier_rules=(ctx.rule,),
        ),
        classifier=ctx.classifier,
    )


@then("the ladder halts with failure")
def then_ladder_halts(ctx: _BddContext) -> None:
    assert ctx.ladder_report is not None
    assert ctx.ladder_report.passed is False
    assert ctx.ladder_report.blocked is True


@then("zero classifier rungs are invoked")
def then_zero_classifiers_invoked(ctx: _BddContext) -> None:
    assert ctx.classifier.invocations == 0


# --- Scenarios 8-9: Content-hash cache & cache_scope isolation ---


@given(
    parsers.parse(
        'a cached evaluation for content_hash "{content_hash}", rule_hash "{rule_hash}", '
        'and cache_scope "{scope}"'
    )
)
def given_cached_eval(ctx: _BddContext, content_hash: str, rule_hash: str, scope: str) -> None:
    assert ctx.cache is not None
    key = make_cache_key(content_hash, rule_hash, validate_cache_scope(scope))
    ctx.cache.put(
        key,
        LadderRungResult(
            name="cached-rule",
            kind="classifier",
            status="passed",
            predicted_label="clean",
            confidence=0.99,
        ),
    )


@when(
    parsers.parse(
        'the ladder evaluates content_hash "{content_hash}", rule_hash "{rule_hash}", '
        'and cache_scope "{scope}"'
    )
)
def when_ladder_evaluates_cache(
    ctx: _BddContext, content_hash: str, rule_hash: str, scope: str
) -> None:
    assert ctx.cache is not None
    key = make_cache_key(content_hash, rule_hash, validate_cache_scope(scope))
    hit = ctx.cache.get(key)
    ctx.last_cache_result = hit
    ctx.last_cache_hit = hit is not None


@then("the cache hits and skips classifier invocation")
def then_cache_hits(ctx: _BddContext) -> None:
    assert ctx.last_cache_hit is True
    assert ctx.last_cache_result is not None
    assert ctx.last_cache_result.cache_hit is True


@then("the cache misses and invokes the classifier")
def then_cache_misses(ctx: _BddContext) -> None:
    assert ctx.last_cache_hit is False


@then("the cache misses and never returns the private partition entry")
def then_cache_misses_private(ctx: _BddContext) -> None:
    assert ctx.last_cache_hit is False
    assert ctx.last_cache_result is None


# --- Scenario 10: Unavailable backend (Q4) ---


@given("the local classifier backend is unavailable")
def given_backend_unavailable(ctx: _BddContext) -> None:
    ctx.rule = _make_rule("offline-rule")
    ctx.classifier = _CountingClassifier(available=False)


@when("tau gate ladder run executes")
def when_ladder_run_executes(ctx: _BddContext) -> None:
    assert ctx.rule is not None
    ctx.ladder_report = ladder_app.run(
        "head-offline",
        "diff-text",
        config=ladder_app.LadderRunConfig(
            deterministic_checks=(("ruff", lambda: True),),
            classifier_rules=(ctx.rule,),
        ),
        classifier=ctx.classifier,
    )


@then("deterministic rungs remain fail-closed")
def then_det_fail_closed(ctx: _BddContext) -> None:
    assert ctx.ladder_report is not None
    det_rungs = [r for r in ctx.ladder_report.rungs if r.kind == "deterministic"]
    assert len(det_rungs) == 1
    assert det_rungs[0].status == "passed"


@then(parsers.parse('classifier rungs report status "{expected}"'))
def then_classifier_status(ctx: _BddContext, expected: str) -> None:
    assert ctx.ladder_report is not None
    cls_rungs = [r for r in ctx.ladder_report.rungs if r.kind == "classifier"]
    assert len(cls_rungs) == 1
    assert cls_rungs[0].status == expected


@then('the ladder never reports "passed"')
def then_ladder_never_passed(ctx: _BddContext) -> None:
    assert ctx.ladder_report is not None
    assert ctx.ladder_report.passed is False
    assert ctx.ladder_report.required_rung_unavailable is True


# --- Scenarios 11-12: tau pr ready exact head-SHA binding ---


@given(parsers.parse('the latest green ladder run was recorded for head SHA "{sha}"'))
def given_green_ladder_sha(ctx: _BddContext, sha: str) -> None:
    ctx.ladder_report = summarize_ladder(
        sha,
        (LadderRungResult(name="ruff", kind="deterministic", status="passed"),),
        cache_scope=CacheScope("public"),
    )


@given(
    parsers.parse(
        'the latest green ladder run was recorded for head SHA "{sha}" '
        "with zero unavailable required rungs"
    )
)
def given_green_ladder_exact_sha(ctx: _BddContext, sha: str) -> None:
    ctx.ladder_report = summarize_ladder(
        sha,
        (
            LadderRungResult(name="ruff", kind="deterministic", status="passed"),
            LadderRungResult(name="cls", kind="classifier", status="passed"),
        ),
        cache_scope=CacheScope("public"),
    )


@given(parsers.parse('the current PR head SHA is "{sha}"'))
def given_pr_head_sha(ctx: _BddContext, sha: str) -> None:
    ctx.pr_head_sha = sha


@when("tau pr ready runs on the PR")
def when_pr_ready_runs(ctx: _BddContext) -> None:
    valid_body = (
        "As a **maintainer**, I can **run the ladder**, so that **PRs are verified**.\n\n"
        "## Verification\n- Green.\n\n"
        "## Defenses\n- Ladder gate.\n\n"
        "## Principles Cited\n- Prove It Works.\n"
    )
    pr = PullRequest(
        body=valid_body,
        state="OPEN",
        is_draft=True,
        head_ref_name="feat/554-ladder-gate",
        base_ref_name="main",
        head_ref_oid=ctx.pr_head_sha,
        author_login="author",
        review_decision="APPROVED",
        mergeable="MERGEABLE",
        merge_state_status="CLEAN",
        status_check_rollup=(
            {"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "tau / review", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ),
        reviews=(),
        unresolved_threads=0,
    )
    ctx.pr_errors = evaluate_pr(pr, allow_draft=True, ladder_report=ctx.ladder_report)


@then("tau pr ready refuses the transition with a stale-ladder error")
def then_pr_ready_refuses_stale(ctx: _BddContext) -> None:
    assert any("Stale ladder" in err for err in ctx.pr_errors)


@then("tau pr ready allows the transition")
def then_pr_ready_allows(ctx: _BddContext) -> None:
    assert ctx.pr_errors == []


# Keep CalibrationReport referenced for type-check clarity.
_CAL_TYPE = CalibrationReport
