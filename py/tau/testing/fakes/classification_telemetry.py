"""In-memory fake for ClassificationTelemetry."""

from __future__ import annotations

from tau.contracts.classification import CacheScope
from tau.contracts.classification_telemetry import ClassificationRecord, OutcomeRecord


class FakeClassificationTelemetry:
    """In-memory cache_scope-isolated fake implementing ClassificationTelemetry."""

    def __init__(self) -> None:
        self._classifications: dict[str, list[ClassificationRecord]] = {}
        self._outcomes: dict[str, list[OutcomeRecord]] = {}

    def append_classification(self, record: ClassificationRecord) -> None:
        self._classifications.setdefault(record.cache_scope.value, []).append(record)

    def read_classifications(self, cache_scope: CacheScope) -> tuple[ClassificationRecord, ...]:
        return tuple(self._classifications.get(cache_scope.value, ()))

    def append_outcome(self, record: OutcomeRecord) -> None:
        self._outcomes.setdefault(record.cache_scope.value, []).append(record)

    def read_outcomes(self, cache_scope: CacheScope) -> tuple[OutcomeRecord, ...]:
        return tuple(self._outcomes.get(cache_scope.value, ()))
