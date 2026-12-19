"""Pure domain logic for scope-isolated classification telemetry (#596).

Zero I/O: cache_scope storage partitioning, same-scope outcome joining,
idempotent CUE eval_case promotion, true-probability calibration & threshold
sweeping, model drift detection, and GitHub PR outcome derivation.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, cast

from tau.contracts.classification import CacheScope
from tau.contracts.classification_telemetry import (
    CalibrationRecommendation,
    ClassificationRecord,
    DriftReport,
    JoinedOutcome,
    OutcomeRecord,
    OutcomeSource,
    PromotedEvalCase,
)
from tau.domain.classification import hash_text, validate_cache_scope
from tau.domain.pr_classify import is_test_path

_DOC_OR_META_SUFFIXES = (".md", ".rst", ".txt", ".cue", ".toml", ".yaml", ".yml", ".json", ".lock")
_TEST_REQUEST_TERMS = ("test", "tests", "unit test", "coverage", "spec", "regression")
_CANDIDATE_THRESHOLDS: tuple[float, ...] = tuple(round(0.50 + 0.05 * i, 2) for i in range(10))
_ECE_BINS = 10
_DRIFT_POWER_FLOOR = 50


def scope_storage_subpath(cache_scope: CacheScope) -> tuple[str, ...]:
    """Map a validated CacheScope to its isolated relative storage path segments."""
    validated = validate_cache_scope(cache_scope.value).value
    if validated == "public":
        return ("public",)
    if validated == "principal":
        return ("principal",)
    _, ring = validated.split(":", 1)
    return ("private", ring)


def _outcome_priority(outcome: OutcomeRecord, order_idx: int) -> tuple[int, str, int]:
    is_manual = 1 if outcome.source == "manual_correction" else 0
    return (is_manual, outcome.recorded_at, order_idx)


def _select_preferred_outcome(
    existing: tuple[OutcomeRecord, tuple[int, str, int]] | None,
    candidate: OutcomeRecord,
    order_idx: int,
) -> tuple[OutcomeRecord, tuple[int, str, int]]:
    prio = _outcome_priority(candidate, order_idx)
    if existing is None or prio >= existing[1]:
        return (candidate, prio)
    return existing


def join_classifications_and_outcomes(
    records: Sequence[ClassificationRecord],
    outcomes: Sequence[OutcomeRecord],
) -> tuple[JoinedOutcome, ...]:
    """Join classifications to matching outcomes strictly within the same cache_scope.

    Manual corrections supersede automatic outcomes; otherwise the latest outcome
    by recorded_at wins. Joins on (content_hash, task_name) first, falling back to
    (pr_head_sha, file_path, task_name) when both sides carry non-empty values.
    """
    by_hash: dict[tuple[str, str, str], tuple[OutcomeRecord, tuple[int, str, int]]] = {}
    by_pr_file: dict[tuple[str, str, str, str], tuple[OutcomeRecord, tuple[int, str, int]]] = {}

    for idx, outcome in enumerate(outcomes):
        scope = validate_cache_scope(outcome.cache_scope.value).value
        if outcome.content_hash:
            hkey = (scope, outcome.content_hash, outcome.task_name)
            by_hash[hkey] = _select_preferred_outcome(by_hash.get(hkey), outcome, idx)
        if outcome.pr_head_sha and outcome.file_path:
            pkey = (scope, outcome.pr_head_sha, outcome.file_path, outcome.task_name)
            by_pr_file[pkey] = _select_preferred_outcome(by_pr_file.get(pkey), outcome, idx)

    joined: list[JoinedOutcome] = []
    for record in records:
        scope = validate_cache_scope(record.cache_scope.value).value
        hkey = (scope, record.content_hash, record.task_name)
        if hkey in by_hash:
            joined.append(
                JoinedOutcome(record=record, outcome=by_hash[hkey][0], join_key="content_hash")
            )
            continue
        if record.pr_head_sha and record.file_path:
            pkey = (scope, record.pr_head_sha, record.file_path, record.task_name)
            if pkey in by_pr_file:
                joined.append(
                    JoinedOutcome(
                        record=record, outcome=by_pr_file[pkey][0], join_key="pr_head_file"
                    )
                )
    return tuple(joined)


def _render_cue_eval_case(
    *,
    case_id: str,
    input_text: str,
    expected_label: str,
    notes: str,
) -> str:
    return (
        "{\n"
        f"\tid:             {json.dumps(case_id)}\n"
        f"\tinput_text:     {json.dumps(input_text)}\n"
        f"\texpected_label: {json.dumps(expected_label)}\n"
        f"\tnotes:          {json.dumps(notes)}\n"
        "}"
    )


def promote_confirmed_cases(
    joined: Sequence[JoinedOutcome],
    *,
    existing_ids: frozenset[str] = frozenset(),
    task_name: str | None = None,
) -> tuple[PromotedEvalCase, ...]:
    """Idempotently turn confirmed JoinedOutcomes into CUE #EvalCase snippets."""
    seen: set[str] = set(existing_ids)
    promoted: list[PromotedEvalCase] = []
    for item in joined:
        if task_name is not None and item.record.task_name != task_name:
            continue
        seed = f"{item.record.task_name}:{item.record.content_hash}:{item.outcome.observed_label}"
        case_id = f"promoted_{item.record.task_name}_{hash_text(seed)[:12]}"
        if case_id in seen:
            continue
        seen.add(case_id)
        input_text = item.record.artifact_ref or item.record.content_hash
        notes = (
            f"record_id={item.record.record_id}; "
            f"outcome_id={item.outcome.outcome_id}; "
            f"source={item.outcome.source}; "
            f"provenance={item.outcome.provenance}"
        )
        snippet = _render_cue_eval_case(
            case_id=case_id,
            input_text=input_text,
            expected_label=item.outcome.observed_label,
            notes=notes,
        )
        promoted.append(
            PromotedEvalCase(
                id=case_id,
                task_name=item.record.task_name,
                input_text=input_text,
                expected_label=item.outcome.observed_label,
                notes=notes,
                record_id=item.record.record_id,
                outcome_id=item.outcome.outcome_id,
                source=item.outcome.source,
                provenance=item.outcome.provenance,
                cue_snippet=snippet,
            )
        )
    return tuple(promoted)


def _true_max_probability(record: ClassificationRecord) -> float:
    if record.probabilities:
        return max(record.probabilities.values())
    return record.confidence


def _compute_ece_and_brier(samples: Sequence[tuple[float, bool]]) -> tuple[float, float]:
    if not samples:
        return (0.0, 0.0)
    n = len(samples)
    brier = sum((prob - (1.0 if correct else 0.0)) ** 2 for prob, correct in samples) / n
    bins: list[list[tuple[float, bool]]] = [[] for _ in range(_ECE_BINS)]
    for prob, correct in samples:
        idx = min(_ECE_BINS - 1, max(0, int(prob * _ECE_BINS)))
        bins[idx].append((prob, correct))
    ece = 0.0
    for bucket in bins:
        if not bucket:
            continue
        avg_prob = sum(p for p, _ in bucket) / len(bucket)
        avg_acc = sum(1.0 if c else 0.0 for _, c in bucket) / len(bucket)
        ece += (len(bucket) / n) * abs(avg_prob - avg_acc)
    return (ece, brier)


def _sweep_min_confidence(
    items: Sequence[JoinedOutcome],
    *,
    precision_bar: float,
    recall_bar: float,
) -> float | None:
    total = len(items)
    for threshold in _CANDIDATE_THRESHOLDS:
        answered = [it for it in items if it.record.confidence >= threshold]
        if not answered:
            continue
        correct_answered = sum(
            1 for it in answered if it.record.raw_label == it.outcome.observed_label
        )
        selective_precision = correct_answered / len(answered)
        recall = correct_answered / total
        if selective_precision >= precision_bar and recall >= recall_bar:
            return threshold
    return None


def calibrate_from_joined(
    joined: Sequence[JoinedOutcome],
    *,
    task_name: str,
    current_min_confidence: float = 0.60,
    precision_bar: float = 0.95,
    recall_bar: float = 0.95,
    min_samples: int = 20,
) -> CalibrationRecommendation:
    """Compute true-probability ECE/Brier and guarded min_confidence recommendation."""
    items = [it for it in joined if it.record.task_name == task_name]
    n = len(items)
    answered = [it for it in items if not it.record.abstained]
    correct_answered = sum(
        1 for it in answered if it.record.predicted_label == it.outcome.observed_label
    )
    raw_correct = sum(1 for it in items if it.record.raw_label == it.outcome.observed_label)
    selective_precision = correct_answered / len(answered) if answered else 0.0
    overall_accuracy = correct_answered / n if n > 0 else 0.0
    raw_accuracy = raw_correct / n if n > 0 else 0.0
    abstention_rate = (n - len(answered)) / n if n > 0 else 0.0

    prob_samples = [
        (_true_max_probability(it.record), it.record.raw_label == it.outcome.observed_label)
        for it in items
    ]
    ece, brier = _compute_ece_and_brier(prob_samples)

    if n < min_samples:
        return CalibrationRecommendation(
            task_name=task_name,
            sample_count=n,
            min_samples=min_samples,
            sufficient_data=False,
            current_min_confidence=current_min_confidence,
            recommended_min_confidence=None,
            selective_precision=selective_precision,
            overall_accuracy=overall_accuracy,
            raw_accuracy=raw_accuracy,
            abstention_rate=abstention_rate,
            ece=ece,
            brier_score=brier,
            reason=(
                f"insufficient joined samples ({n} < {min_samples}); "
                f"keeping current min_confidence={current_min_confidence:.2f}"
            ),
        )

    recommended = _sweep_min_confidence(items, precision_bar=precision_bar, recall_bar=recall_bar)
    if recommended is not None:
        reason = (
            f"recommended min_confidence={recommended:.2f} achieves "
            f"selective_precision>={precision_bar:.2f} and recall>={recall_bar:.2f} over n={n}"
        )
    else:
        reason = (
            f"no threshold in [0.50, 0.95] meets selective_precision>={precision_bar:.2f} "
            f"and recall>={recall_bar:.2f} over n={n}; keeping {current_min_confidence:.2f}"
        )
    return CalibrationRecommendation(
        task_name=task_name,
        sample_count=n,
        min_samples=min_samples,
        sufficient_data=True,
        current_min_confidence=current_min_confidence,
        recommended_min_confidence=recommended,
        selective_precision=selective_precision,
        overall_accuracy=overall_accuracy,
        raw_accuracy=raw_accuracy,
        abstention_rate=abstention_rate,
        ece=ece,
        brier_score=brier,
        reason=reason,
    )


def _index_latest_by_scope_hash(
    records: Sequence[ClassificationRecord],
    task_name: str,
) -> dict[tuple[str, str], ClassificationRecord]:
    indexed: dict[tuple[str, str], ClassificationRecord] = {}
    for rec in records:
        if rec.task_name != task_name:
            continue
        scope = validate_cache_scope(rec.cache_scope.value).value
        key = (scope, rec.content_hash)
        prev = indexed.get(key)
        if prev is None or rec.recorded_at >= prev.recorded_at:
            indexed[key] = rec
    return indexed


def evaluate_drift(  # noqa: PLR0913
    baseline_records: Sequence[ClassificationRecord],
    candidate_records: Sequence[ClassificationRecord],
    *,
    task_name: str,
    baseline_outcomes: Sequence[OutcomeRecord] = (),
    candidate_outcomes: Sequence[OutcomeRecord] = (),
    min_samples: int = 20,
    agreement_floor: float = 0.85,
    max_abstention_delta: float = 0.15,
) -> DriftReport:
    """Compare baseline and candidate records on shared (content_hash, task_name) within scope."""
    base_idx = _index_latest_by_scope_hash(baseline_records, task_name)
    cand_idx = _index_latest_by_scope_hash(candidate_records, task_name)
    shared_keys = sorted(set(base_idx) & set(cand_idx))
    base_model = next((r.model for r in base_idx.values() if r.model), "")
    cand_model = next((r.model for r in cand_idx.values() if r.model), "")
    shared_count = len(shared_keys)

    if shared_count == 0:
        return DriftReport(
            task_name=task_name,
            baseline_model=base_model,
            candidate_model=cand_model,
            shared_count=0,
            min_samples=min_samples,
            sufficient_data=False,
            agreement_rate=0.0,
            baseline_abstain_rate=0.0,
            candidate_abstain_rate=0.0,
            abstention_delta=0.0,
            accuracy_delta=None,
            ece_delta=None,
            drifted=False,
            reasons=(f"insufficient shared samples (0 < {min_samples})",),
            low_power=False,
            power_warning=None,
        )

    pairs = [(base_idx[k], cand_idx[k]) for k in shared_keys]
    agreements = sum(1 for b, c in pairs if b.predicted_label == c.predicted_label)
    agreement_rate = agreements / shared_count
    base_abstain = sum(1 for b, _ in pairs if b.abstained) / shared_count
    cand_abstain = sum(1 for _, c in pairs if c.abstained) / shared_count
    abstention_delta = cand_abstain - base_abstain

    accuracy_delta: float | None = None
    ece_delta: float | None = None
    if baseline_outcomes and candidate_outcomes:
        base_joined = join_classifications_and_outcomes([b for b, _ in pairs], baseline_outcomes)
        cand_joined = join_classifications_and_outcomes([c for _, c in pairs], candidate_outcomes)
        if base_joined and cand_joined:
            base_acc = sum(
                1 for j in base_joined if j.record.raw_label == j.outcome.observed_label
            ) / len(base_joined)
            cand_acc = sum(
                1 for j in cand_joined if j.record.raw_label == j.outcome.observed_label
            ) / len(cand_joined)
            accuracy_delta = cand_acc - base_acc
            base_ece, _ = _compute_ece_and_brier(
                [
                    (
                        _true_max_probability(j.record),
                        j.record.raw_label == j.outcome.observed_label,
                    )
                    for j in base_joined
                ]
            )
            cand_ece, _ = _compute_ece_and_brier(
                [
                    (
                        _true_max_probability(j.record),
                        j.record.raw_label == j.outcome.observed_label,
                    )
                    for j in cand_joined
                ]
            )
            ece_delta = cand_ece - base_ece

    sufficient = shared_count >= min_samples
    reasons: list[str] = []
    if not sufficient:
        reasons.append(f"insufficient shared samples ({shared_count} < {min_samples})")
    else:
        if agreement_rate < agreement_floor:
            reasons.append(f"agreement_rate {agreement_rate:.2f} below floor {agreement_floor:.2f}")
        if abs(abstention_delta) > max_abstention_delta:
            reasons.append(
                f"abstention_delta {abstention_delta:+.2f} exceeds max {max_abstention_delta:.2f}"
            )
    drifted = sufficient and bool(reasons)
    low_power = sufficient and shared_count < _DRIFT_POWER_FLOOR
    power_warning = (
        f"low statistical power (n={shared_count} < {_DRIFT_POWER_FLOOR}); "
        f"drift claims need ~n >= {_DRIFT_POWER_FLOOR}"
        if low_power
        else None
    )
    return DriftReport(
        task_name=task_name,
        baseline_model=base_model,
        candidate_model=cand_model,
        shared_count=shared_count,
        min_samples=min_samples,
        sufficient_data=sufficient,
        agreement_rate=agreement_rate,
        baseline_abstain_rate=base_abstain,
        candidate_abstain_rate=cand_abstain,
        abstention_delta=abstention_delta,
        accuracy_delta=accuracy_delta,
        ece_delta=ece_delta,
        drifted=drifted,
        reasons=tuple(reasons),
        low_power=low_power,
        power_warning=power_warning,
    )


def _is_doc_or_static_metadata(path: str) -> bool:
    lower = path.lower()
    return is_test_path(path) or lower.endswith(_DOC_OR_META_SUFFIXES)


def _unwrap_nodes(raw: object) -> list[dict[str, object]]:
    items: list[object] = []
    if isinstance(raw, dict):
        nodes = cast(dict[str, object], raw).get("nodes")
        if isinstance(nodes, list):
            items = cast(list[object], nodes)
    elif isinstance(raw, list):
        items = cast(list[object], raw)
    return [cast(dict[str, object], entry) for entry in items if isinstance(entry, dict)]


def _thread_requests_tests(thread: dict[str, object]) -> bool:
    for comment in _unwrap_nodes(thread.get("comments")):
        body = str(comment.get("body", "")).lower()
        if any(term in body for term in _TEST_REQUEST_TERMS):
            return True
    return False


def _extract_thread_info(
    pr_payload: Mapping[str, Any],
) -> tuple[set[str], set[str]]:
    flagged_files: set[str] = set()
    test_requested_files: set[str] = set()
    for thread in _unwrap_nodes(pr_payload.get("reviewThreads")):
        path = str(thread.get("path", "")).strip()
        if not path:
            continue
        flagged_files.add(path)
        if _thread_requests_tests(thread):
            test_requested_files.add(path)
    return flagged_files, test_requested_files


def _extract_timestamps(raw: object, key: str) -> list[str]:
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    for item in cast(list[object], raw):
        if isinstance(item, dict):
            ts = str(cast(dict[str, object], item).get(key, "")).strip()
            if ts:
                result.append(ts)
    return result


def _has_post_review_commit(pr_payload: Mapping[str, Any]) -> bool:
    review_times = _extract_timestamps(pr_payload.get("reviews"), "submittedAt")
    if not review_times:
        return False
    first_review = min(review_times)
    commit_times = _extract_timestamps(pr_payload.get("commits"), "committedDate")
    return any(ts > first_review for ts in commit_times)


def _extract_pr_file_paths(raw_files: object) -> list[str]:
    if not isinstance(raw_files, list):
        return []
    paths: list[str] = []
    for entry in cast(list[object], raw_files):
        if isinstance(entry, dict):
            p = str(cast(dict[str, object], entry).get("path", "")).strip()
        elif isinstance(entry, str):
            p = entry.strip()
        else:
            p = ""
        if p:
            paths.append(p)
    return paths


def _needs_test_outcome_for_path(
    path: str,
    *,
    has_test_files: bool,
    test_requested_files: set[str],
) -> tuple[str, OutcomeSource] | None:
    if path in test_requested_files:
        return ("yes", "github_review")
    if _is_doc_or_static_metadata(path):
        return ("no", "github_test_check")
    if has_test_files:
        return ("yes", "github_test_check")
    return None


def _risk_outcome_for_path(
    path: str,
    *,
    flagged_files: set[str],
    pr_state: str,
    post_review_edits: bool,
) -> tuple[str, OutcomeSource] | None:
    if path in flagged_files:
        source: OutcomeSource = "github_post_review_diff" if post_review_edits else "github_review"
        return ("high", source)
    if pr_state == "MERGED" and not post_review_edits:
        return ("low", "github_review")
    return None


def derive_github_pr_outcomes(
    pr_payload: Mapping[str, Any],
    *,
    repo: str,
    pr_number: int,
    cache_scope: CacheScope,
    recorded_at: str,
) -> tuple[OutcomeRecord, ...]:
    """Derive automatic OutcomeRecords per file from a GitHub PR JSON payload."""
    scope = validate_cache_scope(cache_scope.value)
    head_sha = str(pr_payload.get("headRefOid", "")).strip()
    pr_state = str(pr_payload.get("state", "")).upper()
    file_paths = _extract_pr_file_paths(pr_payload.get("files"))
    if not file_paths:
        return ()

    has_test_files = any(is_test_path(p) for p in file_paths)
    flagged_files, test_requested_files = _extract_thread_info(pr_payload)
    post_review_edits = _has_post_review_commit(pr_payload)

    outcomes: list[OutcomeRecord] = []
    for path in file_paths:
        provenance = f"{repo}#{pr_number}@{head_sha}:{path}"
        artifact_ref = f"{repo}#{pr_number}:{path}"
        nt = _needs_test_outcome_for_path(
            path, has_test_files=has_test_files, test_requested_files=test_requested_files
        )
        if nt is not None:
            outcomes.append(
                OutcomeRecord(
                    outcome_id=f"gh_{hash_text(f'{provenance}:needs_test:{nt[0]}')[:16]}",
                    recorded_at=recorded_at,
                    content_hash="",
                    artifact_ref=artifact_ref,
                    task_name="needs_test",
                    observed_label=nt[0],
                    source=nt[1],
                    provenance=provenance,
                    cache_scope=scope,
                    pr_head_sha=head_sha or None,
                    file_path=path,
                )
            )
        rk = _risk_outcome_for_path(
            path,
            flagged_files=flagged_files,
            pr_state=pr_state,
            post_review_edits=post_review_edits,
        )
        if rk is not None:
            outcomes.append(
                OutcomeRecord(
                    outcome_id=f"gh_{hash_text(f'{provenance}:risk:{rk[0]}')[:16]}",
                    recorded_at=recorded_at,
                    content_hash="",
                    artifact_ref=artifact_ref,
                    task_name="risk",
                    observed_label=rk[0],
                    source=rk[1],
                    provenance=provenance,
                    cache_scope=scope,
                    pr_head_sha=head_sha or None,
                    file_path=path,
                )
            )
    return tuple(outcomes)
