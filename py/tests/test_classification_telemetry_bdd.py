"""Executable pytest-bdd scenarios for docs/specs/classification-telemetry.feature (#596)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, scenario, then, when

from tau.contracts.classification import ClassificationResult
from tau.domain.classification import score_confidence
from tau.domain.pr_classify import (
    format_pr_review_table,
    route_file_review,
    split_unified_diff,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FEATURE_FILE = str(REPO_ROOT / "docs" / "specs" / "classification-telemetry.feature")


@scenario(
    FEATURE_FILE,
    (
        "Compute symmetric center-MAD score_confidence and render "
        "unambiguous E=level/max, c=conf PR table"
    ),
)
def test_bdd_score_confidence_and_table() -> None:
    pass


@pytest.fixture
def ctx() -> dict[str, Any]:
    return {}


@given("a 4-level score distribution [0.8, 0.2, 0.0, 0.0] and its mirror [0.0, 0.0, 0.2, 0.8]")
def given_mirror_score_distributions(ctx: dict[str, Any]) -> None:
    ctx["left"] = {"0": 0.8, "1": 0.2, "2": 0.0, "3": 0.0}
    ctx["right"] = {"0": 0.0, "1": 0.0, "2": 0.2, "3": 0.8}


@when("score_confidence and format_pr_review_table evaluate the distribution")
def when_evaluate_score_and_table(ctx: dict[str, Any]) -> None:
    ctx["left_conf"] = score_confidence(ctx["left"])
    ctx["right_conf"] = score_confidence(ctx["right"])
    patch = split_unified_diff("diff --git a/README.md b/README.md\n+docs\n")[0]
    results = (
        ClassificationResult("change_kind", "docs", 0.95, False),
        ClassificationResult("needs_test", "no", 0.95, False, p_yes=0.05),
        ClassificationResult(
            "risk",
            "low",
            ctx["left_conf"],
            False,
            probabilities=ctx["left"],
            expected_score=0.20,
        ),
    )
    decision = route_file_review(patch, results, has_test_changes_in_pr=True)
    ctx["table"] = format_pr_review_table(
        (decision,),
        model="OneJev1.6-9B-GGUF-Q8_0",
        elapsed_ms=10.0,
        concurrency=4,
    )


@then(
    "both mirror distributions yield center-MAD confidence 0.80 matching flide/formats/answers.py"
)
def then_symmetric_center_mad(ctx: dict[str, Any]) -> None:
    assert ctx["left_conf"] == pytest.approx(0.80, abs=1e-9)
    assert ctx["right_conf"] == pytest.approx(0.80, abs=1e-9)


@then(
    "the PR review table formats Risk with modal label, "
    "expected level E=level/3, and confidence c=conf"
)
def then_table_formats_risk(ctx: dict[str, Any]) -> None:
    assert "low (E=0.20/3, c=0.80)" in ctx["table"]
