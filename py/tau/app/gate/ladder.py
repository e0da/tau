"""Transport-agnostic self-review classifier ladder actions (#554)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal, cast

from tau.contracts.classification import (
    CacheScope,
    CalibrationReport,
    ClassifierPort,
    ClassifierUnavailableError,
    ContentHashCachePort,
    GateRuleSpec,
    LadderReport,
    LadderRungResult,
    RungStatus,
)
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


def _save_report(path: Path, report: LadderReport) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(report), indent=2, sort_keys=True), encoding="utf-8")


def _run_classifier_rule(
    rule: GateRuleSpec,
    diff_text: str,
    content_hash: str,
    cfg: LadderRunConfig,
    *,
    classifier: ClassifierPort | None,
    cache: ContentHashCachePort | None,
) -> LadderRungResult:
    rule_hash = rule.task.rule_hash or hash_text(rule.task.name)
    key = make_cache_key(content_hash, rule_hash, cfg.cache_scope)
    if cache is not None and (cached := cache.get(key)) is not None:
        return cached
    if classifier is None:
        return unavailable_classifier_rung(rule, "no classifier backend configured")
    try:
        prediction = classifier.classify(rule.task, diff_text)
    except ClassifierUnavailableError as exc:
        return unavailable_classifier_rung(rule, str(exc))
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
    return evaluated


def run(
    head_sha: str,
    diff_text: str,
    *,
    config: LadderRunConfig | None = None,
    classifier: ClassifierPort | None = None,
    cache: ContentHashCachePort | None = None,
) -> LadderReport:
    """Execute deterministic rungs first, then calibration-gated classifier rungs."""
    cfg = config if config is not None else LadderRunConfig()
    rung_results, det_failed = _run_deterministic_rungs(cfg.deterministic_checks)
    if not det_failed:
        content_hash = hash_text(diff_text)
        for rule in cfg.classifier_rules:
            rung_results.append(
                _run_classifier_rule(
                    rule,
                    diff_text,
                    content_hash,
                    cfg,
                    classifier=classifier,
                    cache=cache,
                )
            )
    report = summarize_ladder(head_sha, tuple(rung_results), cache_scope=cfg.cache_scope)
    if cfg.status_path is not None:
        _save_report(cfg.status_path, report)
    return report


def status(status_path: Path) -> LadderReport | None:
    """Read the latest persisted LadderReport from status_path, or None if absent."""
    if not status_path.is_file():
        return None
    raw = json.loads(status_path.read_text(encoding="utf-8"))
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
