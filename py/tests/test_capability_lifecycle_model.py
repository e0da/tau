from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tau.testing.quint import run_quint_invariant, typecheck_quint_spec
from tau_dev.models_coverage import load_models_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models" / "capability_lifecycle"
MODEL_FILE = MODEL_DIR / "capability_lifecycle.qnt"
DEFECTS_FILE = MODEL_DIR / "capability_lifecycle_defects.qnt"
QUINT_WARMUP_SPECS = (MODEL_FILE, DEFECTS_FILE)


def _load_failure_modes() -> tuple[tuple[str, str, str, str, str], ...]:
    registry = load_models_registry()
    entry: dict[str, Any] = registry["0021"]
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


def test_capability_lifecycle_model_typechecks() -> None:
    for path in (MODEL_FILE, DEFECTS_FILE):
        res = typecheck_quint_spec(path)
        assert res.ok, res.stdout + res.stderr + (res.error or "")


def test_capability_lifecycle_model_invariants_hold() -> None:
    res = run_quint_invariant(
        MODEL_FILE,
        invariant="inv_all",
        max_samples=2000,
        max_steps=30,
        seed="0x21",
        verbosity=1,
    )
    assert res.ok, res.stdout + res.stderr + (res.error or "")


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
    res_defect = run_quint_invariant(
        DEFECTS_FILE,
        main="capability_lifecycle_defects",
        step=defect_action,
        invariant=broken_invariant,
        max_samples=2000,
        max_steps=40,
        seed="0x21",
        verbosity=1,
    )
    out_defect = res_defect.stdout + res_defect.stderr
    assert not res_defect.ok, (
        f"[{fm_id}] Part 1 expected violation for {defect_action} vs {broken_invariant}"
    )
    assert res_defect.status == "violation", (
        f"[{fm_id}] Part 1 expected violation status, got {res_defect.status}:\n{out_defect}"
    )

    # Part 2: Same fault active + routing guard contains it.
    res_mitigated = run_quint_invariant(
        DEFECTS_FILE,
        main="capability_lifecycle_defects",
        step=mitigated_action,
        invariant=broken_invariant,
        max_samples=1000,
        max_steps=40,
        seed="0x21",
        verbosity=1,
    )
    out_mitigated = res_mitigated.stdout + res_mitigated.stderr
    assert res_mitigated.ok, (
        f"[{fm_id}] Part 2 expected [ok] for {mitigated_action} vs {broken_invariant}, "
        f"got:\n{out_mitigated}"
    )
    assert res_mitigated.status == "ok", (
        f"[{fm_id}] Part 2 expected ok status, got {res_mitigated.status}:\n{out_mitigated}"
    )

    # Part 3: Anti-deadlock progress witness is violated (demonstrating progress is reachable).
    res_progress = run_quint_invariant(
        DEFECTS_FILE,
        main="capability_lifecycle_defects",
        step=mitigated_action,
        invariant=progress_witness,
        max_samples=20000,
        max_steps=60,
        seed="0x21",
        verbosity=1,
    )
    out_progress = res_progress.stdout + res_progress.stderr
    assert not res_progress.ok, (
        f"[{fm_id}] Part 3 expected progress witness violation for "
        f"{mitigated_action} vs {progress_witness}"
    )
    assert res_progress.status == "violation", (
        f"[{fm_id}] Part 3 expected violation status, got {res_progress.status}:\n{out_progress}"
    )
