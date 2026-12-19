from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "docs/models/decision-graph"
MODEL_FILE = MODEL_DIR / "decision_graph.qnt"
DEFECTS_FILE = MODEL_DIR / "decision_graph_defects.qnt"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_decision_graph_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_decision_graph_model_invariants_hold() -> None:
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
        ("step_defect_order_dependent", "inv_law1_order_invariance"),
        ("step_defect_sequence_mismatch", "inv_law2_sequence_short_circuit"),
        ("step_defect_all_ignores_fail", "inv_law3_fail_dominates_all"),
        ("step_defect_all_abstain_passes", "inv_law4_all_abstain_never_passes"),
        ("step_defect_non_monotonic", "inv_law5_monotonicity"),
        ("step_defect_kofn_endpoint_mismatch", "inv_law6_k_of_n_endpoints"),
        ("step_defect_non_terminating_fallback", "inv_law7_termination"),
        ("step_defect_branch_undeclared_target", "inv_law8_branch_static_targets"),
    ],
)
def test_decision_graph_seeded_defects_violate(step_action: str, invariant: str) -> None:
    res = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=50",
        "--max-steps=2",
        "--main=decision_graph_defects",
        f"--step={step_action}",
        f"--invariant={invariant}",
        str(DEFECTS_FILE),
    )
    output = res.stdout + res.stderr
    assert res.returncode != 0, f"Expected violation for {step_action} vs {invariant}"
    assert "violation" in output.lower() or "Found an issue" in output, (
        f"Expected Quint violation message for {step_action} vs {invariant}, got:\n{output}"
    )
