"""Conformance tests for `SystemModelPort` implementations."""

from __future__ import annotations

from collections.abc import Callable

from tau.contracts.system_model import SystemModel, SystemModelPort


def check_system_model_conformance(factory: Callable[[], SystemModelPort]) -> None:
    """Verify basic `SystemModelPort` contract invariants."""
    port = factory()
    model = port.load_model()
    assert isinstance(model, SystemModel)
    facts = port.extract_facts(model)
    assert isinstance(facts, tuple)
