"""Transport-agnostic assurance actions (assurance.explain)."""

from __future__ import annotations

from collections.abc import Sequence

from tau.domain.decision_graph import (
    AssuranceExplanation,
    PrFileChange,
    explain_pr_assurance,
    pre_registration_hash,
)


def explain(
    pr_id: str,
    files: Sequence[PrFileChange],
    *,
    config_hash: str | None = None,
    audit_pass_rate: float = 0.10,
    mode: str = "advisory",
) -> AssuranceExplanation:
    """Explain the TEP-12 v0 K_3 assurance verdict for a PR."""
    resolved_hash = (
        config_hash
        if config_hash is not None
        else pre_registration_hash({"audit_pass_rate": audit_pass_rate, "mode": mode})
    )
    return explain_pr_assurance(
        pr_id,
        files,
        config_hash=resolved_hash,
        audit_pass_rate=audit_pass_rate,
        mode=mode,
    )
