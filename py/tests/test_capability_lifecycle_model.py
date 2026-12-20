from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models" / "capability_lifecycle"
MODEL_FILE = MODEL_DIR / "capability_lifecycle.qnt"
DEFECTS_FILE = MODEL_DIR / "capability_lifecycle_defects.qnt"

FAILURE_MODES: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "claimant_crash",
        "step_defect_claimant_crash",
        "inv_single_claimant",
        "step_mitigated_claimant_crash",
        "inv_progress_claimant_crash",
    ),
    (
        "duplicate_requests",
        "step_defect_duplicate_requests",
        "inv_notify_monotonic_and_honest",
        "step_mitigated_duplicate_requests",
        "inv_progress_duplicate_requests",
    ),
    (
        "bus_loss_and_reorder",
        "step_defect_bus_loss_and_reorder",
        "inv_notify_monotonic_and_honest",
        "step_mitigated_bus_loss_and_reorder",
        "inv_progress_bus_loss_and_reorder",
    ),
    (
        "review_rejection",
        "step_defect_review_rejection",
        "inv_invoke_only_pinned_not_revoked",
        "step_mitigated_review_rejection",
        "inv_progress_review_rejection",
    ),
    (
        "overlay_pin_lag",
        "step_defect_overlay_pin_lag",
        "inv_invoke_only_pinned_not_revoked",
        "step_mitigated_overlay_pin_lag",
        "inv_progress_overlay_pin_lag",
    ),
    (
        "revert_after_release",
        "step_defect_revert_after_release",
        "inv_invoke_only_pinned_not_revoked",
        "step_mitigated_revert_after_release",
        "inv_progress_revert_after_release",
    ),
)


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_capability_lifecycle_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_capability_lifecycle_model_invariants_hold() -> None:
    res = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x21",
        "--verbosity=1",
        "--max-samples=2000",
        "--max-steps=30",
        "--invariant=inv_all",
        str(MODEL_FILE),
    )
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize(
    ("fm_id", "defect_action", "broken_invariant", "mitigated_action", "progress_witness"),
    FAILURE_MODES,
    ids=[fm[0] for fm in FAILURE_MODES],
)
def test_capability_lifecycle_fault_containment_triad(
    fm_id: str,
    defect_action: str,
    broken_invariant: str,
    mitigated_action: str,
    progress_witness: str,
) -> None:
    # Part 1: Unguarded fault breaks the invariant.
    res_defect = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x21",
        "--verbosity=1",
        "--max-samples=2000",
        "--max-steps=40",
        "--main=capability_lifecycle_defects",
        f"--step={defect_action}",
        f"--invariant={broken_invariant}",
        str(DEFECTS_FILE),
    )
    out_defect = res_defect.stdout + res_defect.stderr
    assert res_defect.returncode != 0, (
        f"[{fm_id}] Part 1 expected violation for {defect_action} vs {broken_invariant}"
    )
    assert "violation" in out_defect.lower(), (
        f"[{fm_id}] Part 1 expected [violation] message, got:\n{out_defect}"
    )

    # Part 2: Same fault active + routing guard contains it.
    res_mitigated = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x21",
        "--verbosity=1",
        "--max-samples=1000",
        "--max-steps=40",
        "--main=capability_lifecycle_defects",
        f"--step={mitigated_action}",
        f"--invariant={broken_invariant}",
        str(DEFECTS_FILE),
    )
    out_mitigated = res_mitigated.stdout + res_mitigated.stderr
    assert res_mitigated.returncode == 0, (
        f"[{fm_id}] Part 2 expected [ok] for {mitigated_action} vs {broken_invariant}, "
        f"got:\n{out_mitigated}"
    )

    # Part 3: Anti-deadlock progress witness is violated (proving useful progress is reachable).
    res_progress = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x21",
        "--verbosity=1",
        "--max-samples=5000",
        "--max-steps=50",
        "--main=capability_lifecycle_defects",
        f"--step={mitigated_action}",
        f"--invariant={progress_witness}",
        str(DEFECTS_FILE),
    )
    out_progress = res_progress.stdout + res_progress.stderr
    assert res_progress.returncode != 0, (
        f"[{fm_id}] Part 3 expected progress witness violation for "
        f"{mitigated_action} vs {progress_witness}"
    )
    assert "violation" in out_progress.lower(), (
        f"[{fm_id}] Part 3 expected [violation] message, got:\n{out_progress}"
    )
