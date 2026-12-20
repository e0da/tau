"""Transport-agnostic self-review classifier ladder actions (#554, #583)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.classification import (
    CacheKey,
    CacheScope,
    CalibrationReport,
    ClassificationResult,
    ClassifierPort,
    ClassifierUnavailableError,
    ContentHashCachePort,
    GateRuleSpec,
    LadderReport,
    LadderRungResult,
    RungStatus,
    TaskSpec,
)
from tau.contracts.classification_telemetry import (
    ClassificationRecord,
    ClassificationTelemetryPort,
)
from tau.contracts.journal import JournalClient
from tau.domain.classification import hash_text, make_cache_key
from tau.domain.ladder import (
    PUBLIC_SCOPE,
    evaluate_classifier_rung,
    summarize_ladder,
    unavailable_classifier_rung,
)

DeterministicCheck = tuple[str, Callable[[], bool]]


@dataclass(frozen=True)
class LadderRunConfig:
    """Configuration for a self-review classifier ladder execution."""

    deterministic_checks: tuple[DeterministicCheck, ...] = ()
    classifier_rules: tuple[GateRuleSpec, ...] = ()
    calibrations: dict[str, CalibrationReport] = field(default_factory=dict)
    cache_scope: CacheScope = PUBLIC_SCOPE
    status_path: Path | None = None
    max_concurrency: int = 4


def _run_deterministic_rungs(
    checks: tuple[DeterministicCheck, ...],
) -> tuple[list[LadderRungResult], bool]:
    results: list[LadderRungResult] = []
    for name, fn in checks:
        ok = fn()
        results.append(
            LadderRungResult(
                name=name,
                kind="deterministic",
                status="passed" if ok else "failed",
                blocked=not ok,
                reason="" if ok else "deterministic check failed",
            )
        )
        if not ok:
            return results, True
    return results, False


GATE_LADDER_KIND = "gate_ladder"


def _save_report(
    path: Path,
    report: LadderReport,
    *,
    journal_client: JournalClient | None = None,
) -> None:
    client = (
        journal_client if journal_client is not None else default_journal_client(outbox_path=path)
    )
    recorded_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    client.capture(
        {
            "kind": GATE_LADDER_KIND,
            "subject_id": report.head_sha,
            "idempotency_key": f"ladder:{report.head_sha}:{recorded_at}",
            "visibility": "public",
            "payload": asdict(report),
        }
    )


def _evaluate_and_cache(  # noqa: PLR0913
    rule: GateRuleSpec,
    prediction: ClassificationResult,
    key: CacheKey,
    cfg: LadderRunConfig,
    cache: ContentHashCachePort | None,
    *,
    telemetry: ClassificationTelemetryPort | None = None,
    head_sha: str = "",
) -> LadderRungResult:
    cal = cfg.calibrations.get(rule.name)
    evaluated = evaluate_classifier_rung(
        rule,
        prediction,
        calibrated=cal.calibrated if cal is not None else False,
        precision=cal.precision if cal is not None else 0.0,
        recall=cal.recall if cal is not None else 0.0,
    )
    if cache is not None:
        cache.put(key, evaluated)
    if telemetry is not None:
        recorded_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        seed = f"{cfg.cache_scope.value}:{key.content_hash}:{prediction.task_name}:{recorded_at}"
        telemetry.append_classification(
            ClassificationRecord(
                record_id=f"cls_{hash_text(seed)[:16]}",
                recorded_at=recorded_at,
                content_hash=key.content_hash,
                artifact_ref=f"ladder:{head_sha}:{rule.name}"
                if head_sha
                else f"ladder:{rule.name}",
                task_name=prediction.task_name,
                question_kind=prediction.kind,
                model=prediction.model,
                model_version="",
                server_build="",
                debias=1,
                probabilities=dict(prediction.probabilities),
                predicted_label=prediction.predicted_label,
                raw_label=prediction.raw_label,
                confidence=prediction.confidence,
                abstained=prediction.abstained,
                route=evaluated.status,
                route_reasons=(evaluated.reason,) if evaluated.reason else (),
                latency_ms=0.0,
                cache_scope=cfg.cache_scope,
                p_yes=prediction.p_yes,
                expected_score=prediction.expected_score,
                pr_head_sha=head_sha or None,
            )
        )
    return evaluated


_PendingRung = tuple[int, GateRuleSpec, CacheKey]


def _verify_expected_model(
    expected_model: str,
    check_fn: object,
    checked: dict[str, ClassifierUnavailableError | None],
) -> ClassifierUnavailableError | None:
    if expected_model not in checked:
        if not callable(check_fn):
            checked[expected_model] = ClassifierUnavailableError(
                "classifier does not support model identity verification",
                reason_code="unavailable",
            )
        else:
            try:
                check_fn(expected_model)
                checked[expected_model] = None
            except ClassifierUnavailableError as exc:
                checked[expected_model] = exc
    return checked[expected_model]


def _filter_expected_models(
    uncached: list[_PendingRung],
    classifier: ClassifierPort,
    resolved: dict[int, LadderRungResult],
) -> list[_PendingRung]:
    check_fn = getattr(classifier, "check_model_identity", None)
    checked: dict[str, ClassifierUnavailableError | None] = {}
    remaining: list[_PendingRung] = []
    for idx, rule, key in uncached:
        if rule.expected_model is None:
            remaining.append((idx, rule, key))
            continue
        err = _verify_expected_model(rule.expected_model, check_fn, checked)
        if err is not None:
            resolved[idx] = unavailable_classifier_rung(
                rule, str(err), wrong_model=err.reason_code == "wrong_model"
            )
        else:
            remaining.append((idx, rule, key))
    return remaining


def _execute_uncached_rungs(  # noqa: PLR0913
    remaining: list[_PendingRung],
    diff_text: str,
    cfg: LadderRunConfig,
    classifier: ClassifierPort,
    cache: ContentHashCachePort | None,
    resolved: dict[int, LadderRungResult],
    *,
    telemetry: ClassificationTelemetryPort | None = None,
    head_sha: str = "",
) -> None:
    bundle_fn = getattr(classifier, "classify_bundle", None)
    if callable(bundle_fn) and len(remaining) > 1:
        tasks: tuple[TaskSpec, ...] = tuple(rule.task for _, rule, _ in remaining)
        try:
            predictions = cast(tuple[ClassificationResult, ...], bundle_fn(diff_text, tasks))
        except ClassifierUnavailableError as exc:
            for idx, rule, _ in remaining:
                resolved[idx] = unavailable_classifier_rung(
                    rule, str(exc), wrong_model=exc.reason_code == "wrong_model"
                )
            return
        for (idx, rule, key), prediction in zip(remaining, predictions, strict=True):
            resolved[idx] = _evaluate_and_cache(
                rule, prediction, key, cfg, cache, telemetry=telemetry, head_sha=head_sha
            )
        return

    for idx, rule, key in remaining:
        try:
            prediction = classifier.classify(rule.task, diff_text)
        except ClassifierUnavailableError as exc:
            resolved[idx] = unavailable_classifier_rung(
                rule, str(exc), wrong_model=exc.reason_code == "wrong_model"
            )
        else:
            resolved[idx] = _evaluate_and_cache(
                rule, prediction, key, cfg, cache, telemetry=telemetry, head_sha=head_sha
            )


def _run_classifier_rungs(  # noqa: PLR0913
    rules: tuple[GateRuleSpec, ...],
    diff_text: str,
    content_hash: str,
    cfg: LadderRunConfig,
    *,
    classifier: ClassifierPort | None,
    cache: ContentHashCachePort | None,
    telemetry: ClassificationTelemetryPort | None = None,
    head_sha: str = "",
) -> list[LadderRungResult]:
    if not rules:
        return []
    resolved: dict[int, LadderRungResult] = {}
    uncached: list[_PendingRung] = []
    for idx, rule in enumerate(rules):
        rule_hash = rule.task.rule_hash or hash_text(rule.task.name)
        key = make_cache_key(content_hash, rule_hash, cfg.cache_scope)
        if cache is not None and (cached := cache.get(key)) is not None:
            resolved[idx] = cached
        elif classifier is None:
            resolved[idx] = unavailable_classifier_rung(rule, "no classifier backend configured")
        else:
            uncached.append((idx, rule, key))

    if uncached and classifier is not None:
        remaining = _filter_expected_models(uncached, classifier, resolved)
        if remaining:
            _execute_uncached_rungs(
                remaining,
                diff_text,
                cfg,
                classifier,
                cache,
                resolved,
                telemetry=telemetry,
                head_sha=head_sha,
            )

    return [resolved[idx] for idx in range(len(rules))]


def run(
    head_sha: str,
    diff_text: str,
    *,
    config: LadderRunConfig | None = None,
    classifier: ClassifierPort | None = None,
    cache: ContentHashCachePort | None = None,
    telemetry: ClassificationTelemetryPort | None = None,
) -> LadderReport:
    """Execute deterministic rungs first, then calibration-gated classifier rungs."""
    cfg = config if config is not None else LadderRunConfig()
    rung_results, det_failed = _run_deterministic_rungs(cfg.deterministic_checks)
    if not det_failed:
        content_hash = hash_text(diff_text)
        rung_results.extend(
            _run_classifier_rungs(
                cfg.classifier_rules,
                diff_text,
                content_hash,
                cfg,
                classifier=classifier,
                cache=cache,
                telemetry=telemetry,
                head_sha=head_sha,
            )
        )
    report = summarize_ladder(head_sha, tuple(rung_results), cache_scope=cfg.cache_scope)
    if cfg.status_path is not None:
        _save_report(cfg.status_path, report)
    return report


def batch(
    items: Sequence[tuple[str, str]],
    *,
    config: LadderRunConfig | None = None,
    classifier: ClassifierPort | None = None,
    cache: ContentHashCachePort | None = None,
    max_concurrency: int | None = None,
) -> tuple[LadderReport, ...]:
    """Run the ladder over multiple (head_sha, diff_text) items with bounded concurrency."""
    cfg = config if config is not None else LadderRunConfig()
    workers = max_concurrency if max_concurrency is not None else cfg.max_concurrency
    if workers < 1:
        raise ValueError(f"max_concurrency must be >= 1, got {workers}")
    if not items:
        return ()

    def _run_one(item: tuple[str, str]) -> LadderReport:
        head_sha, diff_text = item
        return run(head_sha, diff_text, config=cfg, classifier=classifier, cache=cache)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_run_one, item) for item in items]
        return tuple(future.result() for future in futures)


def status(
    status_path: Path,
    *,
    journal_client: JournalClient | None = None,
) -> LadderReport | None:
    """Read the latest persisted LadderReport from the durable journal, or None if absent."""
    client = (
        journal_client
        if journal_client is not None
        else default_journal_client(outbox_path=status_path)
    )
    records = client.query(kind=GATE_LADDER_KIND)
    if not records:
        return None
    payload = records[-1].get("payload")
    if not isinstance(payload, dict):
        return None
    raw = cast(dict[str, Any], payload)
    rungs = tuple(
        LadderRungResult(
            name=str(item["name"]),
            kind=cast(Literal["deterministic", "classifier"], item["kind"]),
            status=cast(RungStatus, item["status"]),
            blocked=bool(item["blocked"]),
            advisory_warning=bool(item["advisory_warning"]),
            escalated_cold_review=bool(item["escalated_cold_review"]),
            abstained=bool(item["abstained"]),
            cache_hit=bool(item["cache_hit"]),
            reason=str(item.get("reason", "")),
            confidence=item.get("confidence"),
            predicted_label=item.get("predicted_label"),
        )
        for item in raw.get("rungs", [])
    )
    scope_raw = raw.get("cache_scope", {})
    scope_dict = cast(dict[str, object], scope_raw) if isinstance(scope_raw, dict) else {}
    scope_val = str(scope_dict.get("value", "public"))
    return LadderReport(
        head_sha=str(raw["head_sha"]),
        passed=bool(raw["passed"]),
        blocked=bool(raw["blocked"]),
        required_rung_unavailable=bool(raw["required_rung_unavailable"]),
        rungs=rungs,
        cache_scope=CacheScope(value=scope_val),
    )
