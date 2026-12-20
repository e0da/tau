from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models/pr_provenance"
MODEL_FILE = MODEL_DIR / "pr_provenance.qnt"
DEFECTS_FILE = MODEL_DIR / "pr_provenance_defects.qnt"

ALL_INVARIANTS = (
    "inv_snapshot_complete_at_merge",
    "inv_approve_after_request_changes",
    "inv_fix_claim_cites_later_head",
    "inv_reviewed_heads_retained",
)


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_pr_provenance_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_pr_provenance_model_invariants_hold() -> None:
    res = _run_quint(
        "run",
        "--backend=rust",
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
        ("step_defect_merge_without_snapshot", "inv_snapshot_complete_at_merge"),
        ("step_defect_approve_same_head_after_rc", "inv_approve_after_request_changes"),
        ("step_defect_fix_claim_same_head", "inv_fix_claim_cites_later_head"),
        ("step_defect_merge_unretained_reviewed_head", "inv_reviewed_heads_retained"),
    ],
)
def test_pr_provenance_seeded_defects_violate(step_action: str, invariant: str) -> None:
    res = _run_quint(
        "run",
        "--backend=rust",
        "--verbosity=1",
        "--max-samples=50",
        "--max-steps=2",
        "--main=pr_provenance_defects",
        f"--step={step_action}",
        f"--invariant={invariant}",
        str(DEFECTS_FILE),
    )
    output = res.stdout + res.stderr
    assert res.returncode != 0, f"Expected violation for {step_action} vs {invariant}"
    assert "violation" in output.lower() or "Found an issue" in output, (
        f"Expected Quint violation message for {step_action} vs {invariant}, got:\n{output}"
    )

    for other_inv in ALL_INVARIANTS:
        if other_inv == invariant:
            continue
        other_res = _run_quint(
            "run",
            "--backend=rust",
            "--verbosity=1",
            "--max-samples=10",
            "--max-steps=2",
            "--main=pr_provenance_defects",
            f"--step={step_action}",
            f"--invariant={other_inv}",
            str(DEFECTS_FILE),
        )
        assert other_res.returncode == 0, (
            f"Expected {step_action} to preserve {other_inv}, got:\n"
            f"{other_res.stdout}{other_res.stderr}"
        )
