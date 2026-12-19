"""Transport-agnostic spine actions (spine.check)."""

from __future__ import annotations

from tau.domain.spine_gate import StageSubstanceResult, evaluate_stage_substance


def check(spec_text: str, feature_text: str) -> StageSubstanceResult:
    """Evaluate Stage 1/3 substance over spec markdown and Gherkin feature text."""
    return evaluate_stage_substance(spec_text, feature_text)
