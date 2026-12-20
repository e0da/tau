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

CLASSIFICATION_KIND = "classification_telemetry"
OUTCOME_KIND = "classification_outcome"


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
        outbox_path = state_dir / "outbox" if state_dir is not None else None
        self._client: JournalClient = (
            journal_client
            if journal_client is not None
            else default_journal_client(outbox_path=outbox_path)
        )

    def append_classification(self, record: ClassificationRecord) -> None:
        """Capture one ClassificationRecord to the durable journal."""
        scope = validate_scope(record.cache_scope.value)
        payload = serialize_classification(record)
        self._client.capture(
            {
                "kind": CLASSIFICATION_KIND,
                "subject_id": scope.value,
                "idempotency_key": f"cls:{scope.value}:{record.record_id}",
                "visibility": _scope_visibility(scope),
                "payload": payload,
            }
        )

    def read_classifications(self, cache_scope: CacheScope) -> tuple[ClassificationRecord, ...]:
        """Read all ClassificationRecords for the exact cache_scope from the durable journal."""
        scope = validate_scope(cache_scope.value)
        records = self._client.query(kind=CLASSIFICATION_KIND, subject_id=scope.value)
        result: list[ClassificationRecord] = []
        for entry in records:
            payload = entry.get("payload")
            if isinstance(payload, dict):
                result.append(deserialize_classification(cast(dict[str, Any], payload)))
        return tuple(result)

    def append_outcome(self, record: OutcomeRecord) -> None:
        """Capture one OutcomeRecord to the durable journal."""
        scope = validate_scope(record.cache_scope.value)
        payload = serialize_outcome(record)
        self._client.capture(
            {
                "kind": OUTCOME_KIND,
                "subject_id": scope.value,
                "idempotency_key": f"out:{scope.value}:{record.outcome_id}",
                "visibility": _scope_visibility(scope),
                "payload": payload,
            }
        )

    def read_outcomes(self, cache_scope: CacheScope) -> tuple[OutcomeRecord, ...]:
        """Read all OutcomeRecords for the exact cache_scope from the durable journal."""
        scope = validate_scope(cache_scope.value)
        records = self._client.query(kind=OUTCOME_KIND, subject_id=scope.value)
        result: list[OutcomeRecord] = []
        for entry in records:
            payload = entry.get("payload")
            if isinstance(payload, dict):
                result.append(deserialize_outcome(cast(dict[str, Any], payload)))
        return tuple(result)
