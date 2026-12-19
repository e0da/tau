from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "docs/models/hosts-as-desired-state"
MODEL_FILE = MODEL_DIR / "hosts_desired_state.qnt"
DEFECTS_FILE = MODEL_DIR / "hosts_desired_state_defects.qnt"


def _run_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_hosts_desired_state_model_invariants_hold() -> None:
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
        ("step_defect_non_idempotent_second_apply", "inv_convergence_and_idempotency"),
        ("step_defect_undeclared_equal_value_conflict", "inv_role_conflict_and_guarantees"),
        ("step_defect_guaranteed_key_override", "inv_role_conflict_and_guarantees"),
        ("step_defect_unprivileged_check_uses_sudo", "inv_privilege_discipline"),
        ("step_defect_failed_probe_as_drift", "inv_failure_classification_and_no_retry"),
        ("step_defect_blind_retry_on_failure", "inv_failure_classification_and_no_retry"),
        ("step_defect_missing_issue_on_repeated_cause", "inv_failure_classification_and_no_retry"),
        ("step_defect_silent_credentialless_push", "inv_event_first_unpushed_and_loud_push"),
        ("step_defect_missing_canonical_component", "inv_completeness_551"),
    ],
)
def test_hosts_desired_state_seeded_defects_violate(step_action: str, invariant: str) -> None:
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
