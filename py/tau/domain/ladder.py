"""Pure domain logic for the calibration-gated self-review classifier ladder (#554).

Zero I/O: deterministic-first ordering, calibration-gated blocking vs advisory mode,
Q3a abstention handling, Q4 unavailable-backend honesty, and exact head-SHA freshness.
"""

from __future__ import annotations

from tau.contracts.classification import (
    CacheScope,
    ClassificationResult,
    GateRuleSpec,
    LadderReport,
    LadderRungResult,
)

CALIBRATION_FLOOR = 0.95
PUBLIC_SCOPE = CacheScope("public")


def is_blocking_eligible(
    rule: GateRuleSpec,
    *,
    calibrated: bool,
    precision: float,
    recall: float,
) -> bool:
    """Return True iff rule is calibrated and meets >=0.95 precision and recall bars."""
    effective_p_bar = max(rule.precision_bar, CALIBRATION_FLOOR)
    effective_r_bar = max(rule.recall_bar, CALIBRATION_FLOOR)
    return (
        rule.blocking and calibrated and precision >= effective_p_bar and recall >= effective_r_bar
    )


def evaluate_classifier_rung(
    rule: GateRuleSpec,
    result: ClassificationResult,
    *,
    calibrated: bool,
    precision: float,
    recall: float,
) -> LadderRungResult:
    """Evaluate one classifier rung under Q3a abstention and calibration-gated blocking."""
    if result.abstained:
        return LadderRungResult(
            name=rule.name,
            kind="classifier",
            status="abstained",
            blocked=False,
            advisory_warning=True,
            escalated_cold_review=True,
            abstained=True,
            confidence=result.confidence,
            predicted_label=result.predicted_label,
            reason="abstained below min_confidence; escalated to cold review",
        )
    flagged = result.predicted_label == rule.positive_label
    if not flagged:
        return LadderRungResult(
            name=rule.name,
            kind="classifier",
            status="passed",
            blocked=False,
            confidence=result.confidence,
            predicted_label=result.predicted_label,
        )
    if is_blocking_eligible(rule, calibrated=calibrated, precision=precision, recall=recall):
        return LadderRungResult(
            name=rule.name,
            kind="classifier",
            status="blocked",
            blocked=True,
            confidence=result.confidence,
            predicted_label=result.predicted_label,
            reason=f"calibrated blocking violation ({result.confidence:.2f})",
        )
    return LadderRungResult(
        name=rule.name,
        kind="classifier",
        status="advisory",
        blocked=False,
        advisory_warning=True,
        confidence=result.confidence,
        predicted_label=result.predicted_label,
        reason="advisory only (uncalibrated or below 0.95 precision/recall bar)",
    )


def unavailable_classifier_rung(
    rule: GateRuleSpec,
    reason: str,
    *,
    wrong_model: bool = False,
) -> LadderRungResult:
    """Build an explicit unavailable or wrong_model rung result (Q4/REQ-4: never claims passed)."""
    return LadderRungResult(
        name=rule.name,
        kind="classifier",
        status="wrong_model" if wrong_model else "unavailable",
        blocked=False,
        reason=reason,
    )


def summarize_ladder(
    head_sha: str,
    rungs: tuple[LadderRungResult, ...],
    *,
    cache_scope: CacheScope = PUBLIC_SCOPE,
) -> LadderReport:
    """Aggregate rung outcomes into a LadderReport enforcing Q4/REQ-4 no-false-pass."""
    required_unavailable = any(r.status in ("unavailable", "wrong_model", "skipped") for r in rungs)
    blocked = any(r.blocked or (r.kind == "deterministic" and r.status == "failed") for r in rungs)
    passed = (not blocked) and (not required_unavailable)
    return LadderReport(
        head_sha=head_sha,
        passed=passed,
        blocked=blocked,
        required_rung_unavailable=required_unavailable,
        rungs=rungs,
        cache_scope=cache_scope,
    )


def ladder_freshness_error(report: LadderReport | None, current_head_sha: str) -> str | None:
    """Validate that a green ladder report matches the exact current head SHA."""
    if report is None:
        return f"Ladder gate: no ladder run recorded for head {current_head_sha}."
    if report.head_sha != current_head_sha:
        return (
            f"Stale ladder run: latest pass is for head {report.head_sha}, "
            f"but current PR head is {current_head_sha}."
        )
    if report.required_rung_unavailable:
        return (
            f"Ladder gate: required classifier rung unavailable on head {current_head_sha}; "
            "cannot claim passed."
        )
    return (
        None if report.passed else f"Ladder gate: ladder did not pass on head {current_head_sha}."
    )
