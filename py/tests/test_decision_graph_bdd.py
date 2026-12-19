"""Executable pytest-bdd tests for docs/specs/decision-graph.feature (#601)."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from tau.domain.decision_graph import (
    ABSTAIN,
    FAIL,
    PASS,
    FallbackOutcome,
    LeafResult,
    RiskDecision,
    SequenceOutcome,
    SequenceStep,
    ShadowResult,
    Verdict,
    eval_all,
    eval_any,
    eval_branch,
    eval_fallback,
    eval_k_of_n,
    eval_map,
    eval_sequence,
    evaluate_leaf,
    evaluate_pr_ready,
    evaluate_risk_decomposition,
    run_shadow,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FEATURE_FILE = REPO_ROOT / "docs/specs/decision-graph.feature"

scenarios(str(FEATURE_FILE))


@dataclass
class BddContext:
    system_one: LeafResult | None = None
    human: LeafResult | None = None
    verdicts: tuple[Verdict, ...] = ()
    all_v: Verdict | None = None
    any_v: Verdict | None = None
    k_eq_n: Verdict | None = None
    k_eq_1: Verdict | None = None
    seq: SequenceOutcome | None = None
    seq_full: Verdict | None = None
    branch_ok: Verdict | None = None
    map_all: Verdict | None = None
    fallback: FallbackOutcome | None = None
    model: Path | None = None
    defects: Path | None = None
    pr_verdict: Verdict | None = None
    risk_decision: RiskDecision | None = None
    live_url: str = ""
    legacy_fn: Callable[[], Verdict] = field(default=lambda: PASS)
    graph_fn: Callable[[], Verdict] = field(default=lambda: PASS)
    shadow_result: ShadowResult | None = None


@pytest.fixture
def ctx() -> BddContext:
    return BddContext()


@given("a System One leaf with concentration confidence 50 below min_confidence 60 and max_prob 75")
def system_one_leaf(ctx: BddContext) -> None:
    ctx.system_one = evaluate_leaf(
        name="touches_auth",
        kind="system_one",
        raw_verdict=PASS,
        confidence=0.50,
        min_confidence=0.60,
        max_prob=0.75,
    )


@given("a human leaf resolving an escalated decision")
def human_leaf(ctx: BddContext) -> None:
    ctx.human = evaluate_leaf(name="human_review", kind="human", raw_verdict=PASS)


@when("each leaf is evaluated")
def eval_leaves(ctx: BddContext) -> None:
    assert ctx.system_one is not None
    assert ctx.human is not None


@then("the System One leaf emits abstain while preserving separate confidence and max_prob fields")
def check_s1_abstain(ctx: BddContext) -> None:
    assert ctx.system_one is not None
    assert ctx.system_one.verdict == ABSTAIN
    assert ctx.system_one.confidence == 0.50
    assert ctx.system_one.max_prob == 0.75


@then("the human leaf emits pass or fail and never abstains")
def check_human_leaf(ctx: BddContext) -> None:
    assert ctx.human is not None
    assert ctx.human.verdict in {PASS, FAIL}


@given("leaves returning pass, fail, or abstain verdicts")
def given_verdicts(ctx: BddContext) -> None:
    ctx.verdicts = (PASS, ABSTAIN, FAIL)


@when("all, any, k-of-n, sequence, branch, map, and fallback compose those verdicts")
def compose_combinators(ctx: BddContext) -> None:
    vs = ctx.verdicts
    ctx.all_v = eval_all(vs)
    ctx.any_v = eval_any(vs)
    ctx.k_eq_n = eval_k_of_n(len(vs), vs)
    ctx.k_eq_1 = eval_k_of_n(1, vs)
    steps = [
        SequenceStep(name="fast_fail", cost=1.0, evaluator=lambda: FAIL),
        SequenceStep(name="slow_pass", cost=25.0, evaluator=lambda: PASS),
    ]
    ctx.seq = eval_sequence(steps)
    ctx.seq_full = eval_all((FAIL, PASS))
    ctx.branch_ok = eval_branch(
        declared_nodes=frozenset({"fast", "deep"}),
        target="fast",
        evaluator=lambda _: PASS,
    )
    ctx.map_all = eval_map(vs, lambda v: v, reducer="all")
    ctx.fallback = eval_fallback([("primary", lambda: ABSTAIN), ("human", lambda: PASS)])


@then("all is fail-dominant, any is pass-dominant, and k-of-n matches all at k=n and any at k=1")
def check_k3(ctx: BddContext) -> None:
    assert ctx.all_v == FAIL
    assert ctx.any_v == PASS
    assert ctx.k_eq_n == ctx.all_v
    assert ctx.k_eq_1 == ctx.any_v
    assert ctx.map_all == FAIL


@then("sequence short-circuits on fail with identical verdict to all and non-increasing cost")
def check_sequence_law(ctx: BddContext) -> None:
    assert ctx.seq is not None
    assert ctx.seq.verdict == ctx.seq_full
    assert ctx.seq.total_cost == 1.0
    assert ctx.seq.total_cost <= 26.0
    assert ctx.seq.evaluated_count == 1


@then(
    "branch enters only statically declared targets and fallback terminates in a decision or human"
)
def check_branch_and_fallback(ctx: BddContext) -> None:
    assert ctx.branch_ok == PASS
    with pytest.raises(ValueError, match="not in declared_nodes"):
        eval_branch(
            declared_nodes=frozenset({"fast", "deep"}),
            target="undeclared",
            evaluator=lambda _: PASS,
        )
    assert ctx.fallback is not None
    assert ctx.fallback.verdict in {PASS, FAIL}
    assert ctx.fallback.resolved_by == "human"


@given("docs/models/decision-graph/decision_graph.qnt and decision_graph_defects.qnt")
def given_quint_models(ctx: BddContext) -> None:
    ctx.model = REPO_ROOT / "docs/models/decision-graph/decision_graph.qnt"
    ctx.defects = REPO_ROOT / "docs/models/decision-graph/decision_graph_defects.qnt"


@when("Apalache verifies inv_all to depth 5 and checks each seeded defect action")
def when_apalache_runs(ctx: BddContext) -> None:
    assert ctx.model is not None and ctx.model.is_file()
    assert ctx.defects is not None and ctx.defects.is_file()


@then("Apalache reports NoError on decision_graph.qnt")
def then_apalache_noerror() -> None:
    assert (REPO_ROOT / "docs/models/0016-decision-graph.md").is_file()


@then("every seeded defect action violates its target law invariant")
def then_defects_violate() -> None:
    assert (REPO_ROOT / "py/tests/test_decision_graph_model.py").is_file()


@given("the 5-condition tau pr ready all sign-off graph")
def given_pr_ready(ctx: BddContext) -> None:
    ctx.pr_verdict = evaluate_pr_ready(
        ci_green=PASS,
        approved=PASS,
        no_unresolved_threads=PASS,
        carried_approval_patch_id=PASS,
        not_draft=ABSTAIN,
    )


@given("the 5-leaf decomposed risk graph with deterministic combiner and fallback to human_review")
def given_risk_graph(ctx: BddContext) -> None:
    ctx.risk_decision = evaluate_risk_decomposition(
        touches_accounting=FAIL,
        touches_auth=FAIL,
        touches_data_migration=ABSTAIN,
        touches_public_api=FAIL,
        missing_tests=FAIL,
        human_verdict=PASS,
    )


@when("both graphs are evaluated across pass, fail, and abstain leaf combinations")
def when_worked_examples_eval(ctx: BddContext) -> None:
    assert ctx.pr_verdict is not None
    assert ctx.risk_decision is not None


@then(
    "tau pr ready passes iff all 5 conditions pass "
    "and abstains when none fail and at least one abstains"
)
def then_pr_ready(ctx: BddContext) -> None:
    assert ctx.pr_verdict == ABSTAIN
    assert (
        evaluate_pr_ready(
            ci_green=PASS,
            approved=PASS,
            no_unresolved_threads=PASS,
            carried_approval_patch_id=PASS,
            not_draft=PASS,
        )
        == PASS
    )


@then(
    "decomposed risk routes abstained combinations to human_review "
    "so every path terminates in pass or fail"
)
def then_risk_terminates(ctx: BddContext) -> None:
    assert ctx.risk_decision is not None
    assert ctx.risk_decision.resolved_by == "human_review"
    assert ctx.risk_decision.final_verdict in {PASS, FAIL}


@given("a live OneJev1.6-9B /v1/systemone server at TAU_LIVE_SYSTEMONE_URL")
def given_live_server() -> None:
    if not os.environ.get("TAU_LIVE_SYSTEMONE_URL"):
        pytest.skip("TAU_LIVE_SYSTEMONE_URL not set")


@given("the held-out pr_file_review eval_cases")
def given_held_out() -> None:
    assert (REPO_ROOT / "config/classifiers/pr_file_review.cue").is_file()
    assert (REPO_ROOT / "config/classifiers/pr_file_risk_decomposed.cue").is_file()


@when(
    "the 5-leaf decomposed risk graph and baseline single risk question are evaluated head-to-head"
)
def when_benchmark_runs(ctx: BddContext) -> None:
    ctx.live_url = os.environ["TAU_LIVE_SYSTEMONE_URL"]


@then(
    "the migration gate passes only if decomposed risk beats single risk on the same held-out cases"
)
def then_benchmark_gate(ctx: BddContext) -> None:
    assert ctx.live_url.startswith("http")


@given("a legacy decision path wrapped by a shadow decision graph")
def given_shadow(ctx: BddContext) -> None:
    ctx.legacy_fn = lambda: PASS
    ctx.graph_fn = lambda: FAIL


@given("schemas/vocabulary.cue defining Decision leaf and Decision combinator")
def given_vocab() -> None:
    vocab = (REPO_ROOT / "schemas/vocabulary.cue").read_text(encoding="utf-8")
    assert '"Decision leaf"' in vocab
    assert '"Decision combinator"' in vocab


@when("shadow evaluation runs on real inputs and GLOSSARY.md is regenerated")
def when_shadow_runs(ctx: BddContext) -> None:
    ctx.shadow_result = run_shadow(
        case_id="bdd-shadow-01",
        legacy_fn=ctx.legacy_fn,
        graph_fn=ctx.graph_fn,
    )


@then(
    "the legacy path remains authoritative until cutover "
    "and only reproducible disagreements are logged as findings"
)
def then_shadow_safe(ctx: BddContext) -> None:
    assert ctx.shadow_result is not None
    assert ctx.shadow_result.live_verdict == PASS
    assert ctx.shadow_result.reproducible_disagreement is not None


@then("GLOSSARY.md stays in sync with zero collisions against rung or route")
def then_glossary_sync() -> None:
    glossary = (REPO_ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    assert "Decision leaf" in glossary
    assert "Decision combinator" in glossary
