"""Executable pytest-bdd scenarios for Peel 2 of docs/specs/multimodal-parallel-ladder.feature."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, scenario, then, when

from tau.adapters.classifier.cue_loader import load_task_bundle
from tau.adapters.classifier.onejev import OneJevClassifierAdapter
from tau.app.gate import ladder as ladder_app
from tau.composition import process
from tau.contracts.classification import GateRuleSpec
from tests.test_systemone_parallel_pr import mock_systemone_server

REPO_ROOT = Path(__file__).resolve().parents[2]
PR_REVIEW_BUNDLE = REPO_ROOT / "config" / "classifiers" / "pr_file_review.cue"
FEATURE_FILE = str(REPO_ROOT / "docs" / "specs" / "multimodal-parallel-ladder.feature")

pytestmark = pytest.mark.integration


@scenario(FEATURE_FILE, "Evaluate noul, choice, and score questions over /v1/systemone")
def test_bdd_evaluate_primitives() -> None:
    pass


@scenario(
    FEATURE_FILE,
    (
        "Refuse classification when GET /v1/models is unreachable or serves "
        "a different model than expected_model"
    ),
)
def test_bdd_refuse_wrong_model() -> None:
    pass


@scenario(
    FEATURE_FILE,
    "Batch evaluation bounds in-flight requests to max_concurrency and preserves input order",
)
def test_bdd_bounded_parallel_batch() -> None:
    pass


@pytest.fixture
def ctx() -> dict[str, Any]:
    return {}


@given("a native /v1/systemone classifier task with noul, choice, and score primitives")
def given_primitives(ctx: dict[str, Any]) -> None:
    ctx["tasks"] = load_task_bundle(PR_REVIEW_BUNDLE, process=process())


@when("tau classify posts the state and questions to POST /v1/systemone")
def when_post_systemone(ctx: dict[str, Any]) -> None:
    with mock_systemone_server() as (url, _):
        adapter = OneJevClassifierAdapter(url)
        ctx["results"] = adapter.classify_bundle("runtime patch", ctx["tasks"])


@then("noul returns p_yes in [0, 1]")
def then_noul_in_unit_interval(ctx: dict[str, Any]) -> None:
    noul_res = next(r for r in ctx["results"] if r.kind == "noul")
    assert noul_res.p_yes is not None
    assert 0.0 <= noul_res.p_yes <= 1.0


@then("choice and score return probability vectors summing to 1.0 with abstention bounds preserved")
def then_choice_and_score_sum_to_one(ctx: dict[str, Any]) -> None:
    for res in ctx["results"]:
        if res.kind in ("choice", "score"):
            assert sum(res.probabilities.values()) == pytest.approx(1.0)
            assert res.abstained == (res.confidence < 0.60)


@given('a classifier rung pinned to expected_model "OneJev1.6-4B"')
def given_pinned_rung(ctx: dict[str, Any]) -> None:
    task = load_task_bundle(PR_REVIEW_BUNDLE, process=process())[0]
    ctx["rule"] = GateRuleSpec(name="pinned", task=task, expected_model="OneJev1.6-4B")


@when('GET /v1/models is unreachable or serves "OneJev1.6-9B"')
def when_wrong_model(ctx: dict[str, Any]) -> None:
    with mock_systemone_server(models_payload={"models": [{"name": "OneJev1.6-9B"}]}) as (url, _):
        adapter = OneJevClassifierAdapter(url)
        ctx["report"] = ladder_app.run(
            "sha-bdd",
            "patch",
            config=ladder_app.LadderRunConfig(classifier_rules=(ctx["rule"],)),
            classifier=adapter,
        )


@then('the rung reports status "unavailable" or "wrong_model"')
def then_status_wrong_or_unavailable(ctx: dict[str, Any]) -> None:
    assert ctx["report"].rungs[0].status in ("unavailable", "wrong_model")


@then('the rung never reports "passed"')
def then_never_passed(ctx: dict[str, Any]) -> None:
    assert ctx["report"].rungs[0].status != "passed"
    assert not ctx["report"].passed


@given("a batch of 6 classification items with max_concurrency 2")
def given_batch_6(ctx: dict[str, Any]) -> None:
    ctx["items"] = [(f"sha-{i}", f"item-{i} runtime") for i in range(6)]
    ctx["max_concurrency"] = 2


@when("the batch executes against a concurrent /v1/systemone server with variable latency")
def when_batch_executes(ctx: dict[str, Any]) -> None:
    delays = {f"item-{i}": (6 - i) * 0.02 for i in range(6)}
    task = load_task_bundle(PR_REVIEW_BUNDLE, process=process())[0]
    rule = GateRuleSpec(name=task.name, task=task)
    with mock_systemone_server(sleep_by_state=delays) as (url, state):
        adapter = OneJevClassifierAdapter(url)
        ctx["reports"] = ladder_app.batch(
            ctx["items"],
            config=ladder_app.LadderRunConfig(classifier_rules=(rule,), max_concurrency=2),
            classifier=adapter,
            max_concurrency=2,
        )
        ctx["peak_in_flight"] = state["peak_in_flight"]


@then("peak in-flight requests never exceed 2")
def then_peak_le_2(ctx: dict[str, Any]) -> None:
    assert 1 < ctx["peak_in_flight"] <= 2


@then("emitted results match the exact input item order")
def then_exact_order(ctx: dict[str, Any]) -> None:
    assert [r.head_sha for r in ctx["reports"]] == [item[0] for item in ctx["items"]]
