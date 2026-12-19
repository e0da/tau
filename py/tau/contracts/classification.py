"""Contracts for declarative classification (#507) and self-review ladder (#554)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

CacheScopeKind = Literal["public", "private", "principal"]
QuestionKind = Literal["noul", "choice", "score"]
RungStatus = Literal[
    "passed",
    "failed",
    "blocked",
    "advisory",
    "abstained",
    "unavailable",
    "wrong_model",
    "skipped",
]


class ClassifierUnavailableError(RuntimeError):
    """Raised when the configured classifier backend cannot be reached or serves wrong model."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: Literal["unavailable", "wrong_model"] = "unavailable",
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True)
class CacheScope:
    """Validated cache partition scope: public, private:<ring>, or principal."""

    value: str


@dataclass(frozen=True)
class CacheKey:
    """Deterministic cache key partitioned by content, rule, scope, and model identity."""

    content_hash: str
    rule_hash: str
    cache_scope: CacheScope
    model: str = ""
    quant: str = ""
    server_build: str = ""


@dataclass(frozen=True)
class LabelSpec:
    """One allowed label in a declarative classification task."""

    name: str
    description: str


@dataclass(frozen=True)
class CompositionConfig:
    """Calibration, abstention, and fallback routing parameters."""

    temperature: float = 1.0
    min_confidence: float = 0.80
    abstain_label: str = "abstain"
    route_threshold: float = 0.85
    fallback_model: str | None = None


@dataclass(frozen=True)
class NoulCriteria:
    """Optional true/false criteria descriptions for a noul question."""

    true: str = ""
    false: str = ""


@dataclass(frozen=True)
class EvalCase:
    """Labeled fixture case for precision/recall calibration."""

    id: str
    input_text: str
    expected_label: str
    notes: str = ""
    image: str | None = None


@dataclass(frozen=True)
class TaskSpec:
    """Declarative classification task definition."""

    name: str
    description: str
    labels: tuple[LabelSpec, ...] = ()
    composition: CompositionConfig = field(default_factory=CompositionConfig)
    eval_cases: tuple[EvalCase, ...] = ()
    rule_hash: str = ""
    kind: QuestionKind = "choice"
    instructions: str = ""
    noul_criteria: NoulCriteria | None = None
    score_levels: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClassificationResult:
    """Outcome of a single declarative classification call."""

    task_name: str
    predicted_label: str
    confidence: float
    abstained: bool
    probabilities: dict[str, float] = field(default_factory=dict)
    fallback_delegated: bool = False
    model: str = ""
    raw_label: str = ""
    kind: QuestionKind = "choice"
    p_yes: float | None = None
    expected_score: float | None = None
    legend: dict[str, str] = field(default_factory=dict)
    question_id: str = ""


@dataclass(frozen=True)
class BundleResult:
    """Ordered outcome of a multi-question /v1/systemone bundle."""

    results: tuple[ClassificationResult, ...]
    model: str = ""


@dataclass(frozen=True)
class CalibrationReport:
    """Precision/recall calibration summary over a set of EvalCases."""

    task_name: str
    positive_label: str
    total: int
    true_positives: int
    false_positives: int
    false_negatives: int
    abstained_count: int
    precision: float
    recall: float
    calibrated: bool


@dataclass(frozen=True)
class GateRuleSpec:
    """Classifier rung specification with >=0.95 precision/recall bar floor."""

    name: str
    task: TaskSpec
    precision_bar: float = 0.95
    recall_bar: float = 0.95
    blocking: bool = False
    cache_scope: CacheScope = field(default_factory=lambda: CacheScope("public"))
    positive_label: str = "violation"
    expected_model: str | None = None


@dataclass(frozen=True)
class LadderRungResult:
    """Evaluation outcome for one deterministic or classifier ladder rung."""

    name: str
    kind: Literal["deterministic", "classifier"]
    status: RungStatus
    blocked: bool = False
    advisory_warning: bool = False
    escalated_cold_review: bool = False
    abstained: bool = False
    cache_hit: bool = False
    reason: str = ""
    confidence: float | None = None
    predicted_label: str | None = None
    probabilities: dict[str, float] = field(default_factory=dict)
    p_yes: float | None = None
    expected_score: float | None = None


@dataclass(frozen=True)
class LadderReport:
    """Aggregated outcome of running the self-review classifier ladder."""

    head_sha: str
    passed: bool
    blocked: bool
    required_rung_unavailable: bool
    rungs: tuple[LadderRungResult, ...]
    cache_scope: CacheScope = field(default_factory=lambda: CacheScope("public"))


class ClassifierPort(Protocol):
    """Port for local or remote classification backends (e.g., OneJev / llama.cpp)."""

    def classify(self, task: TaskSpec, text: str) -> ClassificationResult:
        """Classify text under task and return raw or calibrated ClassificationResult."""
        ...


class BundleClassifierPort(ClassifierPort, Protocol):
    """Port for multi-question /v1/systemone bundle classification."""

    def check_model_identity(self, expected_model: str | None = None) -> str:
        """Verify served model identity via GET /v1/models."""
        ...

    def classify_bundle(
        self,
        state: str | dict[str, Any],
        tasks: Sequence[TaskSpec],
        *,
        image_paths: Sequence[Path] = (),
        expected_model: str | None = None,
    ) -> tuple[ClassificationResult, ...]:
        """Evaluate all tasks over one shared state in declared order."""
        ...


class ContentHashCachePort(Protocol):
    """Port for scope-partitioned content-hash evaluation cache."""

    def get(self, key: CacheKey) -> LadderRungResult | None:
        """Return cached rung result for exact key, or None on miss."""
        ...

    def put(self, key: CacheKey, result: LadderRungResult) -> None:
        """Persist rung result under exact key without cross-scope leakage."""
        ...
