"""Executable invariants for the software channels model."""

from pathlib import Path

import pytest

from tau.testing.quint import run_quint_invariant, typecheck_quint_spec

SPEC = Path(__file__).resolve().parents[2] / "models/software_channels/software_channels.qnt"


def test_channel_model() -> None:
    typed = typecheck_quint_spec(SPEC)
    assert typed.ok, typed.error or typed.stderr
    result = run_quint_invariant(SPEC, invariant="inv_all", seed=673)
    assert result.ok, result.stdout + result.stderr + (result.error or "")


@pytest.mark.parametrize(
    ("defect_action", "broken_invariant"),
    [
        ("step_defect_cycle", "inv_acyclic"),
        ("step_defect_alpha_before_context", "inv_precedence"),
    ],
)
def test_channel_seeded_defects(defect_action: str, broken_invariant: str) -> None:
    res = run_quint_invariant(
        SPEC, step=defect_action, invariant=broken_invariant, max_samples=1, max_steps=2, seed=673
    )
    assert not res.ok and res.status == "violation", res.stdout + res.stderr + (res.error or "")
