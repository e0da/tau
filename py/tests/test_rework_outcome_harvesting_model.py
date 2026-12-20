from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models/rework_outcome_harvesting"
MODEL_FILE = MODEL_DIR / "rework_outcome_harvesting.qnt"
DEFECTS_FILE = MODEL_DIR / "rework_outcome_harvesting_defects.qnt"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_rework_outcome_harvesting_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_rework_outcome_harvesting_model_invariants_hold() -> None:
    res = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=2000",
        "--max-steps=20",
        "--invariant=inv_all",
        str(MODEL_FILE),
    )
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize(
    ("step_action", "invariant"),
    [
        ("step_defect_wrong_sha_binding", "inv_prefix_sha_binding"),
        ("step_defect_cosmetic_churn_high", "inv_cosmetic_churn_excluded"),
        ("step_defect_premature_clean_negative", "inv_right_censoring"),
        ("step_defect_acausal_timestamp", "inv_causal_time_order"),
        ("step_defect_negative_overrides_positive", "inv_precedence_deterministic"),
        ("step_defect_blames_cochanged_test", "inv_no_cochanged_test_blame"),
    ],
)
def test_rework_outcome_harvesting_seeded_defects_violate(step_action: str, invariant: str) -> None:
    res = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=50",
        "--max-steps=2",
        "--main=rework_outcome_harvesting_defects",
        f"--step={step_action}",
        f"--invariant={invariant}",
        str(DEFECTS_FILE),
    )
    output = res.stdout + res.stderr
    assert res.returncode != 0, f"Expected violation for {step_action} vs {invariant}"
    assert "violation" in output.lower() or "Found an issue" in output, (
        f"Expected Quint violation message for {step_action} vs {invariant}, got:\n{output}"
    )
