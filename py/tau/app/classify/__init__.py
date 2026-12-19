"""Transport-agnostic declarative classification actions (#507)."""

from __future__ import annotations

from tau.contracts.classification import (
    CalibrationReport,
    ClassificationResult,
    ClassifierPort,
    EvalCase,
    TaskSpec,
)
from tau.domain.classification import score_calibration, should_delegate_fallback


def run(
    task: TaskSpec,
    text: str,
    *,
    classifier: ClassifierPort,
    fallback: ClassifierPort | None = None,
) -> ClassificationResult:
    """Classify text under task; delegate to fallback when confidence < route_threshold."""
    first = classifier.classify(task, text)
    if not should_delegate_fallback(first.confidence, task.composition.route_threshold):
        return first
    if fallback is None:
        return ClassificationResult(
            task_name=first.task_name,
            predicted_label=first.predicted_label,
            confidence=first.confidence,
            abstained=first.abstained,
            probabilities=first.probabilities,
            fallback_delegated=True,
            model=first.model,
            raw_label=first.raw_label,
        )
    second = fallback.classify(task, text)
    return ClassificationResult(
        task_name=second.task_name,
        predicted_label=second.predicted_label,
        confidence=second.confidence,
        abstained=second.abstained,
        probabilities=second.probabilities,
        fallback_delegated=True,
        model=second.model,
        raw_label=second.raw_label,
    )


def eval(
    task: TaskSpec,
    cases: tuple[EvalCase, ...] | None = None,
    *,
    classifier: ClassifierPort,
    positive_label: str = "violation",
    precision_bar: float = 0.95,
    recall_bar: float = 0.95,
) -> CalibrationReport:
    """Evaluate task over labeled fixtures and return precision/recall calibration."""
    eval_cases = cases if cases is not None else task.eval_cases
    predictions = tuple(classifier.classify(task, case.input_text) for case in eval_cases)
    return score_calibration(
        task,
        eval_cases,
        predictions,
        positive_label=positive_label,
        precision_bar=precision_bar,
        recall_bar=recall_bar,
    )
