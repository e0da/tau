"""Immutable contracts for scope-isolated classification telemetry (#596)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from tau.contracts.classification import CacheScope, QuestionKind

OutcomeSource = Literal[
    "github_review",
    "github_post_review_diff",
    "github_test_check",
    "manual_correction",
    "post_review_blocker_fix",
    "post_merge_fix_or_revert",
    "linked_miss_issue",
]


@dataclass(frozen=True)
class ClassificationTelemetryConfig:
    """Validated runtime configuration for classification telemetry."""

    default_cache_scope: CacheScope = field(default_factory=lambda: CacheScope("public"))
    min_calibration_samples: int = 20
    drift_agreement_floor: float = 0.85
    drift_abstention_delta_max: float = 0.15
    enabled: bool = True


@dataclass(frozen=True)
class ClassificationRecord:
    """One append-only classification telemetry record partitioned by cache_scope."""

    record_id: str
    recorded_at: str
    content_hash: str
    artifact_ref: str
    task_name: str
    question_kind: QuestionKind
    model: str
    model_version: str
    server_build: str
    debias: int
    probabilities: dict[str, float]
    predicted_label: str
    raw_label: str
    confidence: float
    abstained: bool
    route: str
    route_reasons: tuple[str, ...]
    latency_ms: float
    cache_scope: CacheScope
    p_yes: float | None = None
    expected_score: float | None = None
    pr_head_sha: str | None = None
    file_path: str | None = None


@dataclass(frozen=True)
class OutcomeRecord:
    """One append-only ground-truth outcome record partitioned by cache_scope."""

    outcome_id: str
    recorded_at: str
    content_hash: str
    artifact_ref: str
    task_name: str
    observed_label: str
    source: OutcomeSource
    provenance: str
    cache_scope: CacheScope
    pr_head_sha: str | None = None
    file_path: str | None = None


@dataclass(frozen=True)
class JoinedOutcome:
    """ClassificationRecord joined to its latest matching OutcomeRecord in the same scope."""

    record: ClassificationRecord
    outcome: OutcomeRecord
    join_key: Literal["content_hash", "pr_head_file"]


@dataclass(frozen=True)
class PromotedEvalCase:
    """Idempotently promoted CUE eval_case derived from a confirmed JoinedOutcome."""

    id: str
    task_name: str
    input_text: str
    expected_label: str
    notes: str
    record_id: str
    outcome_id: str
    source: OutcomeSource
    provenance: str
    cue_snippet: str


@dataclass(frozen=True)
class CalibrationRecommendation:
    """True-probability calibration summary and guarded min_confidence recommendation."""

    task_name: str
    sample_count: int
    min_samples: int
    sufficient_data: bool
    current_min_confidence: float
    recommended_min_confidence: float | None
    selective_precision: float
    overall_accuracy: float
    raw_accuracy: float
    abstention_rate: float
    ece: float
    brier_score: float
    reason: str


@dataclass(frozen=True)
class DriftReport:
    """Agreement, abstention, and optional accuracy/ECE drift between two model runs."""

    task_name: str
    baseline_model: str
    candidate_model: str
    shared_count: int
    min_samples: int
    sufficient_data: bool
    agreement_rate: float
    baseline_abstain_rate: float
    candidate_abstain_rate: float
    abstention_delta: float
    accuracy_delta: float | None
    ece_delta: float | None
    drifted: bool
    reasons: tuple[str, ...]
    low_power: bool = False
    power_warning: str | None = None


class ClassificationTelemetry(Protocol):
    """Port for cache_scope-isolated append-only classification telemetry storage."""

    def append_classification(self, record: ClassificationRecord) -> None:
        """Append one ClassificationRecord to its cache_scope partition."""
        ...

    def read_classifications(self, cache_scope: CacheScope) -> tuple[ClassificationRecord, ...]:
        """Read all ClassificationRecords from the exact cache_scope partition."""
        ...

    def append_outcome(self, record: OutcomeRecord) -> None:
        """Append one OutcomeRecord to its cache_scope partition."""
        ...

    def read_outcomes(self, cache_scope: CacheScope) -> tuple[OutcomeRecord, ...]:
        """Read all OutcomeRecords from the exact cache_scope partition."""
        ...


ClassificationTelemetryPort = ClassificationTelemetry
