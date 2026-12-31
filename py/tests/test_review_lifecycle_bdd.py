"""Bind the proposed review lifecycle scenarios to deterministic Model 0026 witnesses."""

from __future__ import annotations

from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tau.testing.quint import QuintResult, run_quint_test

REPO_ROOT = Path(__file__).resolve().parents[2]
LIFECYCLE_FILE = REPO_ROOT / "models" / "review_quorum_policy" / "review_lifecycle.qnt"
QUINT_WARMUP_SPECS = (LIFECYCLE_FILE,)

scenarios(str(REPO_ROOT / "docs" / "specs" / "pr-review-lifecycle.feature"))


@given(parsers.parse('the lifecycle witness "{witness}"'), target_fixture="witness")
def _given_witness(witness: str) -> str:
    return witness


@when("the Ready and merge transitions are evaluated", target_fixture="result")
def _when_run(witness: str) -> QuintResult:
    return run_quint_test(LIFECYCLE_FILE, match=f"^{witness}$", seed="0x854")


@then(parsers.parse("the model {expected}"))
def _then_passes(result: QuintResult, witness: str, expected: str) -> None:
    assert result.ok and "1 passing" in result.stdout, (
        f"{witness} must show that the model {expected}.\n"
        f"{result.stdout}{result.stderr}{result.error or ''}"
    )
