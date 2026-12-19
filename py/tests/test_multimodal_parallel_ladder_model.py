from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "docs/models/multimodal-parallel-ladder"
MODEL_FILE = MODEL_DIR / "multimodal_parallel_ladder.qnt"
DEFECTS_FILE = MODEL_DIR / "multimodal_parallel_ladder_defects.qnt"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_multimodal_parallel_ladder_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_multimodal_parallel_ladder_model_invariants_hold() -> None:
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
        ("step_defect_choice_sum_mismatch", "inv_systemone_primitive_soundness"),
        ("step_defect_bundle_reordered", "inv_bundle_order_and_completeness"),
        ("step_defect_concurrency_overflow", "inv_parallel_batch_and_routing"),
        ("step_defect_high_risk_unrouted", "inv_parallel_batch_and_routing"),
        ("step_defect_wrong_model_passes", "inv_model_identity_fail_closed"),
        ("step_defect_vision_blocks_below_bar", "inv_advisory_vision_rung"),
        ("step_defect_stage_passes_without_real_scenario", "inv_stage_substance_gate"),
        ("step_defect_score_mode_centered_mad", "inv_score_center_mad_soundness"),
        ("step_defect_telemetry_private_in_public", "inv_telemetry_scope_isolation"),
        ("step_defect_outcome_cross_scope_join", "inv_outcome_join_and_promotion"),
        ("step_defect_promote_duplicate_case", "inv_outcome_join_and_promotion"),
    ],
)
def test_multimodal_parallel_ladder_seeded_defects_violate(
    step_action: str, invariant: str
) -> None:
    res = _run_quint(
        "run",
        "--verbosity=1",
        "--max-samples=200",
        "--max-steps=10",
        f"--step={step_action}",
        f"--invariant={invariant}",
        str(DEFECTS_FILE),
    )
    output = res.stdout + res.stderr
    assert res.returncode != 0, f"Expected violation for {step_action} vs {invariant}"
    assert "violation" in output.lower() or "Found an issue" in output, (
        f"Expected Quint violation message for {step_action} vs {invariant}, got:\n{output}"
    )
