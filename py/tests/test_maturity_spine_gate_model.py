from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "docs/models/maturity-and-spine-gate"
MODEL_FILE = MODEL_DIR / "maturity_spine_gate.qnt"
DEFECTS_FILE = MODEL_DIR / "maturity_spine_gate_defects.qnt"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_maturity_spine_gate_model_invariants_hold() -> None:
    res = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=500",
        "--max-steps=15",
        "--invariant=inv_all",
        str(MODEL_FILE),
    )
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize(
    ("step_action", "invariant"),
    [
        ("step_defect_missing_component", "inv_completeness"),
        ("step_defect_overstated_level", "inv_exact_level_soundness"),
        ("step_defect_hand_entered_confidence", "inv_confidence_monotonicity"),
        ("step_defect_two_draft_deadlock", "inv_max_one_draft_unit"),
        ("step_defect_two_draft_deadlock", "inv_deadlock_free"),
        ("step_defect_unmodeled_runtime_ready", "inv_gate_b_runtime_spine"),
        ("step_defect_stateful_l1_exemption", "inv_gate_b_no_stateful_exemption"),
        ("step_defect_unquoted_deferral", "inv_gate_c_no_unquoted_deferral"),
        ("step_defect_public_outbound_leak", "inv_gate_d_outbound_deny_filter"),
        ("step_defect_spec_missing_precedent", "inv_gate_b_runtime_spine"),
    ],
)
def test_maturity_spine_gate_seeded_defects_violate(step_action: str, invariant: str) -> None:
    res = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=200",
        "--max-steps=10",
        f"--step={step_action}",
        f"--invariant={invariant}",
        str(DEFECTS_FILE),
    )
    assert res.returncode != 0, f"Expected violation for {step_action} vs {invariant}"
