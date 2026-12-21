"""Pure domain core for the TEP-12 Assurance Control Loop (e0da/tau#633).

Implements:
- Kleene three-valued logic (K3: PASS, FAIL, ABSTAIN) gating composition.
- Typed TruthLabelEvent ingestion and deterministic deduplication.
- Calibration metrics and out-of-time graduation evaluation for advisory gates.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class K3Verdict(StrEnum):
    """Three-valued Kleene (K3) assurance gate verdict."""

    PASS = "pass"  # noqa: S105
    FAIL = "fail"
    ABSTAIN = "abstain"


PASS: K3Verdict = K3Verdict.PASS
FAIL: K3Verdict = K3Verdict.FAIL
ABSTAIN: K3Verdict = K3Verdict.ABSTAIN


class GateMode(StrEnum):
    """Operating mode of an assurance gate (mirrors schemas/assurance.cue)."""

    ADVISORY = "advisory"
    ENFORCING = "enforcing"


class TruthLabelKind(StrEnum):
    """Ground-truth outcome label kinds (mirrors schemas/assurance.cue #TruthLabelKind)."""

    REVERT = "revert"
    FIX_PR = "fix_pr"
    MISS_ISSUE = "miss_issue"
    PROD_BUG = "prod_bug"
    HUMAN_UAT = "human_uat"
    REVIEW_DEFECT_FOUND = "review_defect_found"


TRUTH_LABEL_KINDS: frozenset[str] = frozenset(kind.value for kind in TruthLabelKind)
DIAGNOSTIC_LABEL_KINDS: frozenset[str] = frozenset(
    {"agreement_l3_l4", "review_clean", "randomized_audit"}
)

DEFAULT_MIN_POSITIVE_SAMPLES: int = 25
MIN_POSITIVE_SAMPLES_FLOOR: int = 9


def _coerce_verdict(value: K3Verdict | str) -> K3Verdict:
    if isinstance(value, K3Verdict):
        return value
    try:
        return K3Verdict(value)
    except ValueError as exc:
        raise ValueError(f"Invalid K3 verdict: {value!r}") from exc


def _validate_unit_interval(name: str, value: float, *, allow_zero: bool = True) -> None:
    lower_ok = value >= 0.0 if allow_zero else value > 0.0
    if not math.isfinite(value) or not lower_ok or value > 1.0:
        bound = "[0.0, 1.0]" if allow_zero else "(0.0, 1.0]"
        raise ValueError(f"{name} must be finite and in {bound}, got {value!r}")


def k3_not(verdict: K3Verdict) -> K3Verdict:
    """Kleene K3 negation: PASS <-> FAIL, ABSTAIN -> ABSTAIN."""
    v = _coerce_verdict(verdict)
    if v is PASS:
        return FAIL
    if v is FAIL:
        return PASS
    return ABSTAIN


def k3_and(*verdicts: K3Verdict) -> K3Verdict:
    """Kleene K3 fail-dominant conjunction.

    Empty evidence returns ABSTAIN (never silently treated as PASS).
    Any FAIL dominates to FAIL; otherwise any ABSTAIN preserves uncertainty
    as ABSTAIN; only all-PASS produces PASS.
    """
    if not verdicts:
        return ABSTAIN
    coerced = tuple(_coerce_verdict(v) for v in verdicts)
    if FAIL in coerced:
        return FAIL
    if ABSTAIN in coerced:
        return ABSTAIN
    return PASS


def k3_or(*verdicts: K3Verdict) -> K3Verdict:
    """Kleene K3 disjunction.

    Empty evidence returns ABSTAIN.
    Any PASS dominates to PASS; otherwise any ABSTAIN preserves uncertainty
    as ABSTAIN; only all-FAIL produces FAIL.
    """
    if not verdicts:
        return ABSTAIN
    coerced = tuple(_coerce_verdict(v) for v in verdicts)
    if PASS in coerced:
        return PASS
    if ABSTAIN in coerced:
        return ABSTAIN
    return FAIL


@dataclass(frozen=True, slots=True)
class TruthLabelEvent:
    """Typed ground-truth outcome event for assurance calibration."""

    event_id: str
    subject_id: str
    kind: TruthLabelKind
    recorded_at: str
    is_defect: bool = True
    propensity: float = 1.0
    source_ref: str = ""

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            raise ValueError("event_id must be non-empty")
        if not self.subject_id.strip():
            raise ValueError("subject_id must be non-empty")
        if type(self.kind) is not TruthLabelKind:
            raise ValueError(f"kind must be a TruthLabelKind, got {self.kind!r}")
        if not self.recorded_at.strip():
            raise ValueError("recorded_at must be non-empty")
        _validate_unit_interval("propensity", self.propensity, allow_zero=False)

    @property
    def dedup_key(self) -> tuple[str, TruthLabelKind, str]:
        """Canonical deduplication key for idempotent truth-label ingestion."""
        return (self.subject_id, self.kind, self.event_id)


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Result of deduplicating and ingesting truth-label events."""

    events: tuple[TruthLabelEvent, ...]
    accepted_count: int
    duplicate_count: int


def ingest_truth_labels(
    incoming: Sequence[TruthLabelEvent],
    *,
    existing: Sequence[TruthLabelEvent] = (),
) -> IngestionResult:
    """Ingest and deduplicate typed truth-label events preserving first-seen order."""
    seen: set[tuple[str, TruthLabelKind, str]] = set()
    ledger: list[TruthLabelEvent] = []
    for event in existing:
        if event.dedup_key not in seen:
            seen.add(event.dedup_key)
            ledger.append(event)

    accepted = 0
    duplicates = 0
    for event in incoming:
        if event.dedup_key in seen:
            duplicates += 1
            continue
        seen.add(event.dedup_key)
        ledger.append(event)
        accepted += 1

    return IngestionResult(
        events=tuple(ledger),
        accepted_count=accepted,
        duplicate_count=duplicates,
    )


@dataclass(frozen=True, slots=True)
class GateEvaluationRecord:
    """Paired gate verdict and ground-truth outcome for one evaluated subject."""

    subject_id: str
    verdict: K3Verdict
    actual_defect: bool

    def __post_init__(self) -> None:
        if not self.subject_id.strip():
            raise ValueError("subject_id must be non-empty")
        object.__setattr__(self, "verdict", _coerce_verdict(self.verdict))


@dataclass(frozen=True, slots=True)
class CalibrationMetrics:
    """Summary calibration metrics for a three-valued (K3) assurance gate.

    Definitions:
    - false_negative_rate = FN / positive_count (0.0 when positive_count == 0)
    - abstain_rate = abstain_count / sample_count (0.0 when sample_count == 0)
    - precision = TP / (TP + FP) (0.0 when TP + FP == 0)
    - recall = TP / positive_count (0.0 when positive_count == 0)
    """

    sample_count: int
    positive_count: int
    true_positives: int
    false_positives: int
    true_negatives: int
    false_negatives: int
    abstain_count: int
    false_negative_rate: float
    abstain_rate: float
    precision: float
    recall: float

    def __post_init__(self) -> None:
        for name, count in (
            ("sample_count", self.sample_count),
            ("positive_count", self.positive_count),
            ("true_positives", self.true_positives),
            ("false_positives", self.false_positives),
            ("true_negatives", self.true_negatives),
            ("false_negatives", self.false_negatives),
            ("abstain_count", self.abstain_count),
        ):
            if count < 0:
                raise ValueError(f"{name} must be >= 0, got {count}")
        for name, rate in (
            ("false_negative_rate", self.false_negative_rate),
            ("abstain_rate", self.abstain_rate),
            ("precision", self.precision),
            ("recall", self.recall),
        ):
            _validate_unit_interval(name, rate)


def _ensure_unique_subjects(records: Sequence[GateEvaluationRecord]) -> None:
    seen_subjects: set[str] = set()
    for record in records:
        if record.subject_id in seen_subjects:
            raise ValueError(f"Duplicate subject_id in calibration records: {record.subject_id!r}")
        seen_subjects.add(record.subject_id)


def compute_calibration_metrics(
    records: Sequence[GateEvaluationRecord],
) -> CalibrationMetrics:
    """Compute division-by-zero-safe calibration metrics over unique subjects."""
    _ensure_unique_subjects(records)
    tp = fp = tn = fn = abstain = 0
    positives = 0

    for record in records:
        if record.actual_defect:
            positives += 1
        if record.verdict is ABSTAIN:
            abstain += 1
        elif record.verdict is FAIL:
            if record.actual_defect:
                tp += 1
            else:
                fp += 1
        elif record.actual_defect:
            fn += 1
        else:
            tn += 1

    sample_count = len(records)
    fnr = fn / positives if positives > 0 else 0.0
    abstain_rate = abstain / sample_count if sample_count > 0 else 0.0
    flagged = tp + fp
    precision = tp / flagged if flagged > 0 else 0.0
    recall = tp / positives if positives > 0 else 0.0

    return CalibrationMetrics(
        sample_count=sample_count,
        positive_count=positives,
        true_positives=tp,
        false_positives=fp,
        true_negatives=tn,
        false_negatives=fn,
        abstain_count=abstain,
        false_negative_rate=fnr,
        abstain_rate=abstain_rate,
        precision=precision,
        recall=recall,
    )


@dataclass(frozen=True, slots=True)
class GraduationCriteria:
    """Out-of-time graduation thresholds required before leaving advisory mode."""

    min_positive_samples: int = DEFAULT_MIN_POSITIVE_SAMPLES
    max_false_negative_rate: float = 0.10
    max_abstain_rate: float = 0.20
    min_precision: float = 0.50
    require_out_of_time: bool = True

    def __post_init__(self) -> None:
        if self.min_positive_samples < MIN_POSITIVE_SAMPLES_FLOOR:
            raise ValueError(
                f"min_positive_samples must be >= {MIN_POSITIVE_SAMPLES_FLOOR}, "
                f"got {self.min_positive_samples}"
            )
        _validate_unit_interval("max_false_negative_rate", self.max_false_negative_rate)
        _validate_unit_interval("max_abstain_rate", self.max_abstain_rate, allow_zero=False)
        _validate_unit_interval("min_precision", self.min_precision)


@dataclass(frozen=True, slots=True)
class GraduationDecision:
    """Outcome of checking whether an advisory gate may graduate to enforcing."""

    graduated: bool
    recommended_mode: GateMode
    metrics: CalibrationMetrics
    blocking_reasons: tuple[str, ...]


def _check_metric_thresholds(
    metrics: CalibrationMetrics,
    criteria: GraduationCriteria,
) -> list[str]:
    reasons: list[str] = []
    if metrics.sample_count == 0 or metrics.positive_count < criteria.min_positive_samples:
        reasons.append(
            f"insufficient_positive_samples: {metrics.positive_count} "
            f"< {criteria.min_positive_samples}"
        )
    if not (metrics.false_negative_rate <= criteria.max_false_negative_rate):
        reasons.append(
            f"false_negative_rate_exceeded: {metrics.false_negative_rate:.4f} "
            f"> {criteria.max_false_negative_rate:.4f}"
        )
    if not (metrics.abstain_rate <= criteria.max_abstain_rate):
        reasons.append(
            f"abstain_rate_exceeded: {metrics.abstain_rate:.4f} > {criteria.max_abstain_rate:.4f}"
        )
    if not (metrics.precision >= criteria.min_precision):
        reasons.append(
            f"precision_below_threshold: {metrics.precision:.4f} < {criteria.min_precision:.4f}"
        )
    return reasons


def evaluate_graduation(
    metrics: CalibrationMetrics,
    *,
    criteria: GraduationCriteria = GraduationCriteria(),
    config_hash: str = "",
    out_of_time_verified: bool = False,
    truth_label_kinds: Sequence[TruthLabelKind] = (),
) -> GraduationDecision:
    """Evaluate whether an advisory gate satisfies TEP-12 graduation criteria."""
    for kind in truth_label_kinds:
        if type(kind) is not TruthLabelKind:
            raise ValueError(f"truth_label_kinds must contain only TruthLabelKind, got {kind!r}")

    reasons: list[str] = []
    if not config_hash.strip():
        reasons.append("missing_config_hash")
    if not truth_label_kinds:
        reasons.append("missing_truth_label_sources")
    if criteria.require_out_of_time and not out_of_time_verified:
        reasons.append("out_of_time_not_verified")

    reasons.extend(_check_metric_thresholds(metrics, criteria))
    graduated = not reasons
    return GraduationDecision(
        graduated=graduated,
        recommended_mode=GateMode.ENFORCING if graduated else GateMode.ADVISORY,
        metrics=metrics,
        blocking_reasons=tuple(reasons),
    )
