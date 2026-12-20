from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "docs/models/decision-graph-topologies"
MODEL_FILE = MODEL_DIR / "decision_graph_topologies.qnt"
DEFECTS_FILE = MODEL_DIR / "decision_graph_topologies_defects.qnt"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_decision_graph_topologies_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_decision_graph_topologies_model_invariants_hold() -> None:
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
        ("step_defect_deferral_silent_pass", "inv_asymmetric_deferral_safe"),
        ("step_defect_router_abstain_skips", "inv_router_specialist_safe"),
        ("step_defect_confirm_wasted_or_silent_clear", "inv_confirm_before_escalate_faithful"),
        ("step_defect_pr_topk_silent_overflow", "inv_pr_topk_aggregator_safe"),
    ],
)
def test_decision_graph_topologies_seeded_defects_violate(step_action: str, invariant: str) -> None:
    res = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=50",
        "--max-steps=2",
        "--main=decision_graph_topologies_defects",
        f"--step={step_action}",
        f"--invariant={invariant}",
        str(DEFECTS_FILE),
    )
    output = res.stdout + res.stderr
    assert res.returncode != 0, f"Expected violation for {step_action} vs {invariant}"
    assert "violation" in output.lower() or "Found an issue" in output, (
        f"Expected Quint violation message for {step_action} vs {invariant}, got:\n{output}"
    )
