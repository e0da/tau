from pathlib import Path

import pytest

from tau.testing.quint import run_quint_invariant, typecheck_quint_spec

MODEL = Path(__file__).resolve().parents[2] / "models/github_event_loop/github_event_loop.qnt"
QUINT_WARMUP_SPECS = (MODEL,)


def test_model_typechecks() -> None:
    res = typecheck_quint_spec(MODEL)
    assert res.ok, res.stdout + res.stderr + (res.error or "")


def test_invariants_hold() -> None:
    res = run_quint_invariant(MODEL, invariant="inv_all", max_samples=500, max_steps=20)
    assert res.ok, res.stdout + res.stderr + (res.error or "")


@pytest.mark.parametrize(
    ("defect", "invariant"),
    [
        ("duplicate_dispatch", "inv_idempotent_delivery"),
        ("cross_boundary_leak", "inv_boundary_scoped_dispatch"),
        ("premature_pointer_arm", "inv_pointer_advances_safely"),
    ],
)
def test_seeded_defect_violates_invariant(defect: str, invariant: str) -> None:
    res = run_quint_invariant(
        MODEL, step=f"step_defect_{defect}", invariant=invariant, max_samples=5, max_steps=2
    )
    assert not res.ok and res.status == "violation", res.stdout + res.stderr + (res.error or "")
