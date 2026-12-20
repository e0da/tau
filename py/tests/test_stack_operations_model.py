from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tau_dev.models_coverage import load_models_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models" / "stack_operations"
MODEL_FILE = MODEL_DIR / "stack_operations.qnt"
DEFECTS_FILE = MODEL_DIR / "stack_operations_defects.qnt"


def _load_failure_modes() -> tuple[tuple[str, str, str, str, str], ...]:
    registry = load_models_registry()
    entry: dict[str, Any] = registry["0022"]
    return tuple(
        (
            str(fm["id"]),
            str(fm["defect_action"]),
            str(fm["broken_invariant"]),
            str(fm["mitigated_action"]),
            str(fm["progress_witness"]),
        )
        for fm in entry["failure_modes"]
    )


FAILURE_MODES = _load_failure_modes()


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_stack_operations_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = _run_quint("typecheck", str(path))
        assert res.returncode == 0, res.stdout + res.stderr


def test_stack_operations_model_invariants_hold() -> None:
    res = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x22",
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
def test_stack_operations_fault_containment_triad(
    fm_id: str,
    defect_action: str,
    broken_invariant: str,
    mitigated_action: str,
    progress_witness: str,
) -> None:
    res_defect = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x22",
        "--verbosity=1",
        "--max-samples=2000",
        "--max-steps=40",
        "--main=stack_operations_defects",
        f"--step={defect_action}",
        f"--invariant={broken_invariant}",
        str(DEFECTS_FILE),
    )
    out_defect = res_defect.stdout + res_defect.stderr
    assert res_defect.returncode != 0, (
        f"[{fm_id}] Part 1 expected violation for {defect_action} vs {broken_invariant}"
    )
    assert "[violation]" in out_defect, (
        f"[{fm_id}] Part 1 expected [violation] message, got:\n{out_defect}"
    )

    res_mitigated = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x22",
        "--verbosity=1",
        "--max-samples=1000",
        "--max-steps=40",
        "--main=stack_operations_defects",
        f"--step={mitigated_action}",
        f"--invariant={broken_invariant}",
        str(DEFECTS_FILE),
    )
    out_mitigated = res_mitigated.stdout + res_mitigated.stderr
    assert res_mitigated.returncode == 0, (
        f"[{fm_id}] Part 2 expected [ok] for {mitigated_action} vs {broken_invariant}, "
        f"got:\n{out_mitigated}"
    )
    assert "[ok]" in out_mitigated, f"[{fm_id}] Part 2 expected [ok] message, got:\n{out_mitigated}"

    res_progress = _run_quint(
        "run",
        "--backend=rust",
        "--seed=0x22",
        "--verbosity=1",
        "--max-samples=20000",
        "--max-steps=60",
        "--main=stack_operations_defects",
        f"--step={mitigated_action}",
        f"--invariant={progress_witness}",
        str(DEFECTS_FILE),
    )
    out_progress = res_progress.stdout + res_progress.stderr
    assert res_progress.returncode != 0, (
        f"[{fm_id}] Part 3 expected progress witness violation for "
        f"{mitigated_action} vs {progress_witness}"
    )
    assert "[violation]" in out_progress, (
        f"[{fm_id}] Part 3 expected [violation] message, got:\n{out_progress}"
    )
