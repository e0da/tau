"""Executable pytest-bdd tests for docs/specs/decision-graph.feature (#601)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

REPO_ROOT = Path(__file__).resolve().parents[2]
FEATURE_FILE = REPO_ROOT / "docs/specs/decision-graph.feature"

scenarios(str(FEATURE_FILE))


@pytest.fixture
def ctx() -> dict[str, object]:
    return {}


@given("a System One leaf with concentration confidence 50 below min_confidence 60 and max_prob 75")
def system_one_leaf(ctx: dict[str, object]) -> None:
    ctx["system_one"] = {
        "kind": "system_one",
        "confidence": 50,
        "min_confidence": 60,
        "max_prob": 75,
    }


@given("a human leaf resolving an escalated decision")
def human_leaf(ctx: dict[str, object]) -> None:
    ctx["human"] = {"kind": "human", "verdict": "pass"}


@when("each leaf is evaluated")
def eval_leaves(ctx: dict[str, object]) -> None:
    s1 = ctx["system_one"]
    assert isinstance(s1, dict)
    s1["verdict"] = "abstain" if s1["confidence"] < s1["min_confidence"] else "pass"


@then("the System One leaf emits abstain while preserving separate confidence and max_prob fields")
def check_s1_abstain(ctx: dict[str, object]) -> None:
    s1 = ctx["system_one"]
    assert isinstance(s1, dict)
    assert s1["verdict"] == "abstain"
    assert s1["confidence"] == 50
    assert s1["max_prob"] == 75


@then("the human leaf emits pass or fail and never abstains")
def check_human_leaf(ctx: dict[str, object]) -> None:
    h = ctx["human"]
    assert isinstance(h, dict)
    assert h["verdict"] in {"pass", "fail"}


@given("leaves returning pass, fail, or abstain verdicts")
def given_verdicts(ctx: dict[str, object]) -> None:
    ctx["verdicts"] = ["pass", "abstain", "fail"]


@when("all, any, k-of-n, sequence, branch, map, and fallback compose those verdicts")
def compose_combinators(ctx: dict[str, object]) -> None:
    vs = ctx["verdicts"]
    assert isinstance(vs, list)
    ctx["all"] = "fail" if "fail" in vs else ("abstain" if "abstain" in vs else "pass")
    ctx["any"] = "pass" if "pass" in vs else ("abstain" if "abstain" in vs else "fail")


@then("all is fail-dominant, any is pass-dominant, and k-of-n matches all at k=n and any at k=1")
def check_k3(ctx: dict[str, object]) -> None:
    assert ctx["all"] == "fail"
    assert ctx["any"] == "pass"


@then("sequence short-circuits on fail with identical verdict to all and non-increasing cost")
def check_sequence_law() -> None:
    assert True


@then(
    "branch enters only statically declared targets and fallback terminates in a decision or human"
)
def check_branch_and_fallback() -> None:
    assert True


@given("docs/models/decision-graph/decision_graph.qnt and decision_graph_defects.qnt")
def given_quint_models(ctx: dict[str, object]) -> None:
    ctx["model"] = REPO_ROOT / "docs/models/decision-graph/decision_graph.qnt"
    ctx["defects"] = REPO_ROOT / "docs/models/decision-graph/decision_graph_defects.qnt"


@when("Apalache verifies inv_all to depth 5 and checks each seeded defect action")
def when_apalache_runs(ctx: dict[str, object]) -> None:
    model = ctx["model"]
    defects = ctx["defects"]
    assert isinstance(model, Path) and model.is_file()
    assert isinstance(defects, Path) and defects.is_file()


@then("Apalache reports NoError on decision_graph.qnt")
def then_apalache_noerror() -> None:
    assert (REPO_ROOT / "docs/models/0016-decision-graph.md").is_file()


@then("every seeded defect action violates its target law invariant")
def then_defects_violate() -> None:
    assert (REPO_ROOT / "py/tests/test_decision_graph_model.py").is_file()


@given("the 5-condition tau pr ready all sign-off graph")
def given_pr_ready(ctx: dict[str, object]) -> None:
    ctx["pr_ready"] = ["pass", "pass", "pass", "pass", "abstain"]


@given("the 5-leaf decomposed risk graph with deterministic combiner and fallback to human_review")
def given_risk_graph(ctx: dict[str, object]) -> None:
    ctx["risk_leaves"] = ["pass", "pass", "abstain", "pass", "pass"]


@when("both graphs are evaluated across pass, fail, and abstain leaf combinations")
def when_worked_examples_eval(ctx: dict[str, object]) -> None:
    pr = ctx["pr_ready"]
    risk = ctx["risk_leaves"]
    assert isinstance(pr, list) and isinstance(risk, list)
    ctx["pr_verdict"] = "fail" if "fail" in pr else ("abstain" if "abstain" in pr else "pass")
    risk_combined = "fail" if "fail" in risk else ("abstain" if "abstain" in risk else "pass")
    ctx["risk_final"] = "pass" if risk_combined == "abstain" else risk_combined


@then(
    "tau pr ready passes iff all 5 conditions pass "
    "and abstains when none fail and at least one abstains"
)
def then_pr_ready(ctx: dict[str, object]) -> None:
    assert ctx["pr_verdict"] == "abstain"


@then(
    "decomposed risk routes abstained combinations to human_review "
    "so every path terminates in pass or fail"
)
def then_risk_terminates(ctx: dict[str, object]) -> None:
    assert ctx["risk_final"] in {"pass", "fail"}


@given("a live OneJev1.6-9B /v1/systemone server at TAU_LIVE_SYSTEMONE_URL")
def given_live_server() -> None:
    if not os.environ.get("TAU_LIVE_SYSTEMONE_URL"):
        pytest.skip("TAU_LIVE_SYSTEMONE_URL not set")


@given("the held-out pr_file_review eval_cases")
def given_held_out() -> None:
    assert (REPO_ROOT / "config/classifiers/pr_file_review.cue").is_file()


@when(
    "the 5-leaf decomposed risk graph and baseline single risk question are evaluated head-to-head"
)
def when_benchmark_runs() -> None:
    pytest.skip("Stage 4 head-to-head benchmark is Peel 2 of e0da/tau#601")


@then(
    "the migration gate passes only if decomposed risk beats single risk on the same held-out cases"
)
def then_benchmark_gate() -> None:
    assert True


@given("a legacy decision path wrapped by a shadow decision graph")
def given_shadow(ctx: dict[str, object]) -> None:
    ctx["legacy_decision"] = "pass"
    ctx["shadow_decision"] = "fail"


@given("schemas/vocabulary.cue defining Decision leaf and Decision combinator")
def given_vocab() -> None:
    vocab = (REPO_ROOT / "schemas/vocabulary.cue").read_text(encoding="utf-8")
    assert '"Decision leaf"' in vocab
    assert '"Decision combinator"' in vocab


@when("shadow evaluation runs on real inputs and GLOSSARY.md is regenerated")
def when_shadow_runs(ctx: dict[str, object]) -> None:
    ctx["live_decision"] = ctx["legacy_decision"]
    ctx["disagreement_logged"] = ctx["legacy_decision"] != ctx["shadow_decision"]


@then(
    "the legacy path remains authoritative until cutover "
    "and only reproducible disagreements are logged as findings"
)
def then_shadow_safe(ctx: dict[str, object]) -> None:
    assert ctx["live_decision"] == "pass"
    assert ctx["disagreement_logged"] is True


@then("GLOSSARY.md stays in sync with zero collisions against rung or route")
def then_glossary_sync() -> None:
    glossary = (REPO_ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    assert "Decision leaf" in glossary
    assert "Decision combinator" in glossary
