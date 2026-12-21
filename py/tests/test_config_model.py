"""Executable invariants for the config precedence model."""

from pathlib import Path

import pytest

from tau.testing.quint import run_quint_invariant, typecheck_quint_spec

SPEC = Path(__file__).resolve().parents[2] / "models/config_precedence/config_precedence.qnt"


def test_config_model() -> None:
    typed = typecheck_quint_spec(SPEC)
    assert typed.ok, typed.error or typed.stderr
    result = run_quint_invariant(SPEC, invariant="inv_all", seed=673)
    assert result.ok, result.stdout + result.stderr + (result.error or "")


@pytest.mark.parametrize(
    ("defect_action", "broken_invariant"),
    [
        ("step_defect_global_leak", "inv_isolation"),
        ("step_defect_stale_default", "inv_coherence"),
        ("step_defect_wrong_precedence", "inv_precedence"),
    ],
)
def test_config_seeded_defects(defect_action: str, broken_invariant: str) -> None:
    res = run_quint_invariant(
        SPEC, step=defect_action, invariant=broken_invariant, max_samples=1, max_steps=2, seed=673
    )
    assert not res.ok and res.status == "violation", res.stdout + res.stderr + (res.error or "")
