"""Journal-backed classification telemetry store (#649)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from tau.adapters.classification_telemetry.fs import (
    deserialize_classification,
    deserialize_outcome,
    serialize_classification,
    serialize_outcome,
    validate_scope,
)
from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.classification import CacheScope
from tau.contracts.classification_telemetry import ClassificationRecord, OutcomeRecord
from tau.contracts.journal import JournalClient
from tau.domain.journal import build_journal_record, query_all, record_subject

CLASSIFICATION_KIND = "classification_telemetry"


def _scope_visibility(cache_scope: CacheScope) -> str:
    validated = validate_scope(cache_scope.value).value
    if validated == "principal":
        return "private:principal"
    return validated


class JournalClassificationTelemetry:
    """Durable journal adapter implementing ClassificationTelemetryPort."""

    def __init__(
        self,
        *,
        journal_client: JournalClient | None = None,
        state_dir: Path | None = None,
    ) -> None:
        del state_dir
        self._client: JournalClient = (
            journal_client if journal_client is not None else default_journal_client()
        )

    def append_classification(self, record: ClassificationRecord) -> None:
        """Capture one ClassificationRecord to the durable journal."""
        scope = validate_scope(record.cache_scope.value)
        payload = serialize_classification(record)
        payload["event_type"] = "classification"
        self._client.capture(
            build_journal_record(
                kind=CLASSIFICATION_KIND,
                external_id=f"classification:{scope.value}",
                visibility=_scope_visibility(scope),
                observed_at=record.recorded_at,
                source_updated_at=record.recorded_at,
                payload=payload,
            )
        )

    def read_classifications(self, cache_scope: CacheScope) -> tuple[ClassificationRecord, ...]:
        """Read all ClassificationRecords for the exact cache_scope from the durable journal."""
        scope = validate_scope(cache_scope.value)
        expected_vis = _scope_visibility(scope)
        records = query_all(
            self._client,
            kind=CLASSIFICATION_KIND,
            subject_id=f"classification:{scope.value}",
        )
        result: list[ClassificationRecord] = []
        for entry in records:
            subject = record_subject(entry)
            if subject is not None and subject.get("visibility") != expected_vis:
                continue
            payload = entry.get("payload")
            if isinstance(payload, dict):
                row = cast(dict[str, Any], payload)
                if row.get("event_type") == "classification":
                    result.append(deserialize_classification(row))
        return tuple(result)

    def append_outcome(self, record: OutcomeRecord) -> None:
        """Capture one OutcomeRecord to the durable journal."""
        scope = validate_scope(record.cache_scope.value)
        payload = serialize_outcome(record)
        payload["event_type"] = "outcome"
        self._client.capture(
            build_journal_record(
                kind=CLASSIFICATION_KIND,
                external_id=f"outcome:{scope.value}",
                visibility=_scope_visibility(scope),
                observed_at=record.recorded_at,
                source_updated_at=record.recorded_at,
                payload=payload,
            )
        )

    def read_outcomes(self, cache_scope: CacheScope) -> tuple[OutcomeRecord, ...]:
        """Read all OutcomeRecords for the exact cache_scope from the durable journal."""
        scope = validate_scope(cache_scope.value)
        expected_vis = _scope_visibility(scope)
        records = query_all(
            self._client,
            kind=CLASSIFICATION_KIND,
            subject_id=f"outcome:{scope.value}",
        )
        result: list[OutcomeRecord] = []
        for entry in records:
            subject = record_subject(entry)
            if subject is not None and subject.get("visibility") != expected_vis:
                continue
            payload = entry.get("payload")
            if isinstance(payload, dict):
                row = cast(dict[str, Any], payload)
                if row.get("event_type") == "outcome":
                    result.append(deserialize_outcome(row))
        return tuple(result)
