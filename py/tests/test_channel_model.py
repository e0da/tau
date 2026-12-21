"""Executable invariants for the software channels model."""

from pathlib import Path

from tau.testing.quint import run_quint_invariant, typecheck_quint_spec

SPEC = Path(__file__).resolve().parents[2] / "models/software_channels/software_channels.qnt"


def test_channel_model() -> None:
    typed = typecheck_quint_spec(SPEC)
    assert typed.ok, typed.error or typed.stderr
    result = run_quint_invariant(SPEC, invariant="inv_all", backend="rust", seed=673)
    assert result.ok, result.error or result.stderr
