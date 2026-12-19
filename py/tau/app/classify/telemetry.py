"""Transport-agnostic classification telemetry, outcome, calibrate, and drift actions (#596)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from tau.contracts.classification import CacheScope
from tau.contracts.classification_telemetry import (
    CalibrationRecommendation,
    ClassificationTelemetryPort,
    DriftReport,
    JoinedOutcome,
    OutcomeRecord,
    PromotedEvalCase,
)
from tau.contracts.process import Process
from tau.domain.classification import hash_text, validate_cache_scope
from tau.domain.classification_telemetry import (
    calibrate_from_joined,
    derive_github_pr_outcomes,
    evaluate_drift,
    join_classifications_and_outcomes,
    promote_confirmed_cases,
)

_EXISTING_ID_RE = re.compile(r'\bid:\s*"([^"]+)"')
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def harvest(
    repo: str,
    pr_number: int,
    *,
    process: Process,
    telemetry: ClassificationTelemetryPort,
    cache_scope: CacheScope | None = None,
) -> tuple[OutcomeRecord, ...]:
    """Fetch GitHub PR metadata via gh CLI, derive automatic outcomes, and persist them."""
    scope = validate_cache_scope(cache_scope.value if cache_scope is not None else "public")
    cmd = (
        "gh",
        "pr",
        "view",
        str(pr_number),
        "-R",
        repo,
        "--json",
        "headRefOid,state,files,reviews,commits",
    )
    res = process.run(cmd)
    if res.status != 0:
        detail = res.err.strip() or res.out.strip()
        raise RuntimeError(f"failed to harvest GitHub PR {repo}#{pr_number}: {detail}")
    payload = cast(dict[str, Any], json.loads(_ANSI_ESCAPE_RE.sub("", res.out)))
    outcomes = derive_github_pr_outcomes(
        payload,
        repo=repo,
        pr_number=pr_number,
        cache_scope=scope,
        recorded_at=_utc_now_iso(),
    )
    for outcome in outcomes:
        telemetry.append_outcome(outcome)
    return outcomes


def record(  # noqa: PLR0913
    content_hash: str,
    task_name: str,
    observed_label: str,
    provenance: str,
    *,
    telemetry: ClassificationTelemetryPort,
    artifact_ref: str = "",
    cache_scope: CacheScope | None = None,
    pr_head_sha: str | None = None,
    file_path: str | None = None,
) -> OutcomeRecord:
    """Append a manual_correction ground-truth OutcomeRecord to the exact cache_scope."""
    scope = validate_cache_scope(cache_scope.value if cache_scope is not None else "public")
    recorded_at = _utc_now_iso()
    seed = f"{scope.value}:{content_hash}:{task_name}:{observed_label}:{recorded_at}"
    record = OutcomeRecord(
        outcome_id=f"manual_{hash_text(seed)[:16]}",
        recorded_at=recorded_at,
        content_hash=content_hash,
        artifact_ref=artifact_ref,
        task_name=task_name,
        observed_label=observed_label,
        source="manual_correction",
        provenance=provenance,
        cache_scope=scope,
        pr_head_sha=pr_head_sha,
        file_path=file_path,
    )
    telemetry.append_outcome(record)
    return record


def join(
    *,
    telemetry: ClassificationTelemetryPort,
    task_name: str | None = None,
    cache_scope: CacheScope | None = None,
) -> tuple[JoinedOutcome, ...]:
    """Join classifications and outcomes strictly within cache_scope."""
    scope = validate_cache_scope(cache_scope.value if cache_scope is not None else "public")
    records = telemetry.read_classifications(scope)
    outcomes = telemetry.read_outcomes(scope)
    joined = join_classifications_and_outcomes(records, outcomes)
    if task_name is not None:
        return tuple(item for item in joined if item.record.task_name == task_name)
    return joined


def promote_cases(
    *,
    telemetry: ClassificationTelemetryPort,
    task_name: str,
    existing_cue: Path | None = None,
    cache_scope: CacheScope | None = None,
) -> tuple[PromotedEvalCase, ...]:
    """Promote confirmed outcome-joined records idempotently into CUE eval_cases."""
    joined = join(telemetry=telemetry, task_name=task_name, cache_scope=cache_scope)
    existing_ids: frozenset[str] = frozenset()
    if existing_cue is not None and existing_cue.is_file():
        text = existing_cue.read_text(encoding="utf-8")
        existing_ids = frozenset(_EXISTING_ID_RE.findall(text))
    return promote_confirmed_cases(joined, existing_ids=existing_ids, task_name=task_name)


def calibrate(  # noqa: PLR0913
    *,
    telemetry: ClassificationTelemetryPort,
    task_name: str,
    current_min_confidence: float = 0.60,
    precision_bar: float = 0.95,
    recall_bar: float = 0.95,
    min_samples: int = 20,
    cache_scope: CacheScope | None = None,
) -> CalibrationRecommendation:
    """Compute true-probability calibration and guarded min_confidence recommendation."""
    joined = join(telemetry=telemetry, task_name=task_name, cache_scope=cache_scope)
    return calibrate_from_joined(
        joined,
        task_name=task_name,
        current_min_confidence=current_min_confidence,
        precision_bar=precision_bar,
        recall_bar=recall_bar,
        min_samples=min_samples,
    )


def drift(  # noqa: PLR0913
    *,
    telemetry: ClassificationTelemetryPort,
    task_name: str,
    baseline_model: str,
    candidate_model: str,
    min_samples: int = 20,
    agreement_floor: float = 0.85,
    max_abstention_delta: float = 0.15,
    cache_scope: CacheScope | None = None,
) -> DriftReport:
    """Evaluate drift between baseline_model and candidate_model within cache_scope."""
    scope = validate_cache_scope(cache_scope.value if cache_scope is not None else "public")
    records = telemetry.read_classifications(scope)
    outcomes = telemetry.read_outcomes(scope)
    base_records = tuple(r for r in records if r.model == baseline_model)
    cand_records = tuple(r for r in records if r.model == candidate_model)
    return evaluate_drift(
        base_records,
        cand_records,
        task_name=task_name,
        baseline_outcomes=outcomes,
        candidate_outcomes=outcomes,
        min_samples=min_samples,
        agreement_floor=agreement_floor,
        max_abstention_delta=max_abstention_delta,
    )
