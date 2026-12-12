"""Verify the issue-label reconciliation model and its seeded defects."""

import subprocess
from pathlib import Path

import pytest
from pytest_bdd import parsers, scenarios, then, when

_ROOT = Path(__file__).resolve().parents[2]
_MODEL = _ROOT / "docs" / "models" / "issue-labels"
scenarios(str(_ROOT / "docs/specs/issue-labels.feature"))
_CASES = (
    ("bypass_authority", "inv_authority"),
    ("guess_kind", "inv_triage"),
    ("omit_label", "inv_projection"),
    ("discard_workflow_label", "inv_preservation"),
    ("unstable_disposition", "inv_idempotence"),
)


def _run_quint(model: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "quint",
            "run",
            model,
            "--verbosity=1",
            "--seed=417",
            "--max-samples=500",
            "--max-steps=2",
            *arguments,
        ],
        cwd=_MODEL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_model_invariants() -> None:
    run = _run_quint("issue_labels.qnt", "--invariants", *(invariant for _, invariant in _CASES))
    assert run.returncode == 0, run.stdout + run.stderr


@when(parsers.parse('the model explores reconciliation for "{outcome}"'), target_fixture="observed")
def explore_reconciliation(outcome: str) -> tuple[str, subprocess.CompletedProcess[str]]:
    return outcome, _run_quint("issue_labels.qnt", f"--observation={outcome}")


@then("it reaches that outcome")
def check_observation(observed: tuple[str, subprocess.CompletedProcess[str]]) -> None:
    outcome, run = observed
    assert run.returncode == 0, run.stdout + run.stderr
    assert f"[observed] Observed {outcome}" in run.stdout


@pytest.mark.parametrize(("action", "invariant"), _CASES, ids=[action for action, _ in _CASES])
def test_model_rejects_seeded_defect(action: str, invariant: str) -> None:
    run = _run_quint("issue_label_defects.qnt", f"--step={action}", f"--invariant={invariant}")
    assert run.returncode != 0
    assert "[violation]" in run.stdout + run.stderr, run.stdout + run.stderr
