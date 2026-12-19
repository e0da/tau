"""Transport-agnostic declarative classification actions (#507, #583)."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from tau.contracts.classification import (
    BundleClassifierPort,
    CalibrationReport,
    ClassificationResult,
    ClassifierPort,
    EvalCase,
    TaskSpec,
)
from tau.domain.classification import score_calibration, should_delegate_fallback
from tau.domain.pr_classify import (
    FilePatch,
    FileReviewDecision,
    build_pr_file_review_tasks,
    route_file_review,
    split_unified_diff,
)


@dataclass(frozen=True)
class PRReviewReport:
    """Result of classifying every file patch in a PR or unified diff."""

    pr_ref: str
    model: str
    concurrency: int
    elapsed_ms: float
    decisions: tuple[FileReviewDecision, ...]


def pr(
    diff_text: str,
    *,
    pr_ref: str,
    classifier: BundleClassifierPort,
    tasks: tuple[TaskSpec, ...] | None = None,
    concurrency: int = 4,
    expected_model: str | None = None,
) -> PRReviewReport:
    """Split diff_text per file, run bounded parallel bundles, and route files to review."""
    if concurrency < 1:
        raise ValueError(f"concurrency must be >= 1, got {concurrency}")
    bundle_tasks = tasks if tasks is not None else build_pr_file_review_tasks()
    patches = split_unified_diff(diff_text)
    started = time.perf_counter()

    if expected_model is not None:
        classifier.check_model_identity(expected_model)

    if not patches:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return PRReviewReport(
            pr_ref=pr_ref,
            model=expected_model or "",
            concurrency=concurrency,
            elapsed_ms=elapsed_ms,
            decisions=(),
        )

    has_test_changes = any(patch.is_test_file for patch in patches)

    def _classify_one(patch: FilePatch) -> tuple[ClassificationResult, ...]:
        return classifier.classify_bundle(patch.patch_text, bundle_tasks)

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(_classify_one, patch) for patch in patches]
        ordered_results = [future.result() for future in futures]

    decisions = tuple(
        route_file_review(patch, results, has_test_changes_in_pr=has_test_changes)
        for patch, results in zip(patches, ordered_results, strict=True)
    )
    served_model = next(
        (res.model for results in ordered_results for res in results if res.model),
        expected_model or "",
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return PRReviewReport(
        pr_ref=pr_ref,
        model=served_model,
        concurrency=concurrency,
        elapsed_ms=elapsed_ms,
        decisions=decisions,
    )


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
