"""Executable Quint model & fault-containment tests for Model 0026 (#772)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tau.testing.quint import run_quint_invariant, typecheck_quint_spec
from tau_dev.models_coverage import load_models_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models" / "review_quorum_policy"
MODEL_FILE = MODEL_DIR / "review_quorum_policy.qnt"
DEFECTS_FILE = MODEL_DIR / "review_quorum_policy_defects.qnt"
QUINT_WARMUP_SPECS = (MODEL_FILE, DEFECTS_FILE)


def _load_failure_modes() -> tuple[tuple[str, str, str, str, str], ...]:
    registry = load_models_registry()
    entry: dict[str, Any] = registry["0026"]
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


def test_review_quorum_policy_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = typecheck_quint_spec(path)
        assert res.ok, res.stdout + res.stderr + (res.error or "")


def test_review_quorum_policy_model_invariants_hold() -> None:
    res = run_quint_invariant(
        MODEL_FILE,
        invariant="inv_all",
        max_samples=2000,
        max_steps=30,
        seed="0x26",
        verbosity=1,
    )
    assert res.ok, res.stdout + res.stderr + (res.error or "")


@pytest.mark.parametrize(
    ("fm_id", "defect_action", "broken_invariant", "mitigated_action", "progress_witness"),
    FAILURE_MODES,
    ids=[fm[0] for fm in FAILURE_MODES],
)
def test_review_quorum_policy_fault_containment_triad(
    fm_id: str,
    defect_action: str,
    broken_invariant: str,
    mitigated_action: str,
    progress_witness: str,
) -> None:
    # Part 1: Unguarded fault breaks the invariant.
    res_defect = run_quint_invariant(
        DEFECTS_FILE,
        main="review_quorum_policy_defects",
        step=defect_action,
        invariant=broken_invariant,
        max_samples=2000,
        max_steps=40,
        seed="0x26",
        verbosity=1,
    )
    out_defect = res_defect.stdout + res_defect.stderr
    assert not res_defect.ok, (
        f"[{fm_id}] Part 1 expected violation for {defect_action} vs {broken_invariant}"
    )
    assert res_defect.status == "violation", (
        f"[{fm_id}] Part 1 expected violation status, got {res_defect.status}:\n{out_defect}"
    )

    # Part 2: Guarded system contains the fault.
    res_mitigated = run_quint_invariant(
        DEFECTS_FILE,
        main="review_quorum_policy_defects",
        step=mitigated_action,
        invariant=broken_invariant,
        max_samples=2000,
        max_steps=30,
        seed="0x26",
        verbosity=1,
    )
    assert res_mitigated.ok, (
        f"[{fm_id}] Part 2 expected [ok] for {mitigated_action} vs {broken_invariant}:\n"
        f"{res_mitigated.stdout}{res_mitigated.stderr}"
    )

    # Part 3: Anti-deadlock progress witness fires.
    res_progress = run_quint_invariant(
        DEFECTS_FILE,
        main="review_quorum_policy_defects",
        step=mitigated_action,
        invariant=progress_witness,
        max_samples=2000,
        max_steps=40,
        seed="0x26",
        verbosity=1,
    )
    out_progress = res_progress.stdout + res_progress.stderr
    assert not res_progress.ok and res_progress.status == "violation", (
        f"[{fm_id}] Part 3 expected progress witness violation for {progress_witness}:\n"
        f"{out_progress}"
    )
