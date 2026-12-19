from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "docs/models/classifier-ladder"
MODEL_FILE = MODEL_DIR / "classifier_ladder.qnt"
DEFECTS_FILE = MODEL_DIR / "classifier_ladder_defects.qnt"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_classifier_ladder_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_classifier_ladder_model_invariants_hold() -> None:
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
        ("step_defect_abstain_mismatch", "inv_abstention_and_fallback_soundness"),
        ("step_defect_fallback_wrong_route", "inv_abstention_and_fallback_soundness"),
        ("step_defect_below_bar_blocks", "inv_calibration_gated_blocking"),
        ("step_defect_abstention_blocks", "inv_calibration_gated_blocking"),
        ("step_defect_classifier_before_det", "inv_deterministic_first_ordering"),
        ("step_defect_cache_cross_scope", "inv_content_hash_cache_soundness"),
        ("step_defect_cache_hit_reinvokes", "inv_content_hash_cache_soundness"),
        ("step_defect_stale_sha_pr_ready", "inv_pre_review_head_sha_and_no_false_pass"),
        ("step_defect_unavailable_false_pass", "inv_pre_review_head_sha_and_no_false_pass"),
        ("step_defect_missing_canonical_component", "inv_completeness_551"),
    ],
)
def test_classifier_ladder_seeded_defects_violate(step_action: str, invariant: str) -> None:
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
