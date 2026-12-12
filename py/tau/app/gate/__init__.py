"""Resource-oriented gate actions (`gate.plan`)."""

from __future__ import annotations

from collections.abc import Sequence

from tau.domain.gate import GatePlan, GateTier, plan_gate

__all__ = ["plan"]


def plan(changed_files: Sequence[str], *, tier: GateTier = "T1") -> GatePlan:
    """Compute the deterministic assurance gate plan for `changed_files`."""
    return plan_gate(changed_files, tier=tier)
