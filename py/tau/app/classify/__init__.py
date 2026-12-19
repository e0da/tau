"""Transport-agnostic declarative classification actions (#507, #583)."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from tau.contracts.classification import (
    BundleClassifierPort,
    CacheScope,
    CalibrationReport,
    ClassificationResult,
    ClassifierPort,
    EvalCase,
    TaskSpec,
)
from tau.contracts.classification_telemetry import (
    ClassificationRecord,
    ClassificationTelemetryPort,
)
from tau.domain.classification import hash_text, score_calibration, should_delegate_fallback
from tau.domain.pr_classify import (
    FilePatch,
    FileReviewDecision,
    format_pr_review_table,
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

    def format_table(self) -> str:
        """Render this report as a deterministic Markdown table."""
        return format_pr_review_table(
            self.decisions,
            model=self.model,
            elapsed_ms=self.elapsed_ms,
            concurrency=self.concurrency,
        )


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _record_classification(  # noqa: PLR0913
    telemetry: ClassificationTelemetryPort | None,
    result: ClassificationResult,
    *,
    content_hash: str,
    artifact_ref: str,
    cache_scope: CacheScope,
    route: str = "",
    route_reasons: tuple[str, ...] = (),
    latency_ms: float = 0.0,
    pr_head_sha: str | None = None,
    file_path: str | None = None,
    debias: int = 1,
    model_version: str = "",
    server_build: str = "",
) -> None:
    if telemetry is None:
        return
    recorded_at = _utc_now_iso()
    seed = f"{cache_scope.value}:{content_hash}:{result.task_name}:{recorded_at}:{result.model}"
    telemetry.append_classification(
        ClassificationRecord(
            record_id=f"cls_{hash_text(seed)[:16]}",
            recorded_at=recorded_at,
            content_hash=content_hash,
            artifact_ref=artifact_ref,
            task_name=result.task_name,
            question_kind=result.kind,
            model=result.model,
            model_version=model_version,
            server_build=server_build,
            debias=debias,
            probabilities=dict(result.probabilities),
            predicted_label=result.predicted_label,
            raw_label=result.raw_label,
            confidence=result.confidence,
            abstained=result.abstained,
            route=route,
            route_reasons=route_reasons,
            latency_ms=latency_ms,
            cache_scope=cache_scope,
            p_yes=result.p_yes,
            expected_score=result.expected_score,
            pr_head_sha=pr_head_sha,
            file_path=file_path,
        )
    )


def pr(  # noqa: PLR0913
    diff_text: str,
    *,
    pr_ref: str,
    classifier: BundleClassifierPort,
    tasks: tuple[TaskSpec, ...],
    concurrency: int = 4,
    expected_model: str | None = None,
    telemetry: ClassificationTelemetryPort | None = None,
    cache_scope: CacheScope | None = None,
    pr_head_sha: str | None = None,
) -> PRReviewReport:
    """Split diff_text per file, run bounded parallel bundles, and route files to review."""
    if concurrency < 1:
        raise ValueError(f"concurrency must be >= 1, got {concurrency}")
    bundle_tasks = tasks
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
        state = {
            "file_path": patch.path,
            "additions": patch.additions,
            "deletions": patch.deletions,
            "diff": patch.patch_text,
        }
        return classifier.classify_bundle(state, bundle_tasks)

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
    scope = cache_scope if cache_scope is not None else CacheScope("public")
    if telemetry is not None:
        per_file_ms = elapsed_ms / len(patches)
        for patch, results, decision in zip(patches, ordered_results, decisions, strict=True):
            content_hash = hash_text(patch.patch_text)
            artifact_ref = f"{pr_ref}:{patch.path}" if pr_ref else patch.path
            for res in results:
                _record_classification(
                    telemetry,
                    res,
                    content_hash=content_hash,
                    artifact_ref=artifact_ref,
                    cache_scope=scope,
                    route=decision.route,
                    route_reasons=decision.reasons,
                    latency_ms=per_file_ms,
                    pr_head_sha=pr_head_sha,
                    file_path=patch.path,
                )
    return PRReviewReport(
        pr_ref=pr_ref,
        model=served_model,
        concurrency=concurrency,
        elapsed_ms=elapsed_ms,
        decisions=decisions,
    )


def run(  # noqa: PLR0913
    task: TaskSpec,
    text: str,
    *,
    classifier: ClassifierPort,
    fallback: ClassifierPort | None = None,
    telemetry: ClassificationTelemetryPort | None = None,
    cache_scope: CacheScope | None = None,
    artifact_ref: str = "",
) -> ClassificationResult:
    """Classify text under task; delegate to fallback when confidence < route_threshold."""
    started = time.perf_counter()
    first = classifier.classify(task, text)
    if not should_delegate_fallback(first.confidence, task.composition.route_threshold):
        final = first
    elif fallback is None:
        final = replace(first, fallback_delegated=True)
    else:
        second = fallback.classify(task, text)
        final = replace(second, fallback_delegated=True)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    _record_classification(
        telemetry,
        final,
        content_hash=hash_text(text),
        artifact_ref=artifact_ref,
        cache_scope=cache_scope if cache_scope is not None else CacheScope("public"),
        route="fallback" if final.fallback_delegated else "primary",
        latency_ms=elapsed_ms,
    )
    return final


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
