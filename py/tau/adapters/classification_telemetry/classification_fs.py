"""Append-only cache_scope-isolated JSONL store for classification telemetry (#596)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from tau.contracts.classification import CacheScope, QuestionKind
from tau.contracts.classification_telemetry import (
    ClassificationRecord,
    OutcomeRecord,
    OutcomeSource,
)
from tau.domain.classification import validate_cache_scope
from tau.domain.classification_telemetry import scope_storage_subpath


def default_telemetry_state_dir() -> Path:
    """Resolve default telemetry state dir under ~/.local/state/tau/telemetry."""
    return Path.home() / ".local" / "state" / "tau" / "telemetry"


def _serialize_classification(record: ClassificationRecord) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "record_id": record.record_id,
        "recorded_at": record.recorded_at,
        "content_hash": record.content_hash,
        "artifact_ref": record.artifact_ref,
        "task_name": record.task_name,
        "question_kind": record.question_kind,
        "model": record.model,
        "model_version": record.model_version,
        "server_build": record.server_build,
        "debias": record.debias,
        "probabilities": dict(record.probabilities),
        "predicted_label": record.predicted_label,
        "raw_label": record.raw_label,
        "confidence": record.confidence,
        "abstained": record.abstained,
        "route": record.route,
        "route_reasons": list(record.route_reasons),
        "latency_ms": record.latency_ms,
        "cache_scope": validate_cache_scope(record.cache_scope.value).value,
    }
    if record.p_yes is not None:
        payload["p_yes"] = record.p_yes
    if record.expected_score is not None:
        payload["expected_score"] = record.expected_score
    if record.pr_head_sha is not None:
        payload["pr_head_sha"] = record.pr_head_sha
    if record.file_path is not None:
        payload["file_path"] = record.file_path
    return payload


def _deserialize_classification(raw: dict[str, Any]) -> ClassificationRecord:
    raw_probs = raw.get("probabilities", {})
    probs = (
        {
            str(k): float(v)
            for k, v in cast(dict[object, object], raw_probs).items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }
        if isinstance(raw_probs, dict)
        else {}
    )
    raw_reasons = raw.get("route_reasons", [])
    reasons = (
        tuple(str(r) for r in cast(list[object], raw_reasons))
        if isinstance(raw_reasons, list)
        else ()
    )
    p_yes = raw.get("p_yes")
    expected_score = raw.get("expected_score")
    pr_head_sha = raw.get("pr_head_sha")
    file_path = raw.get("file_path")
    return ClassificationRecord(
        record_id=str(raw["record_id"]),
        recorded_at=str(raw["recorded_at"]),
        content_hash=str(raw["content_hash"]),
        artifact_ref=str(raw.get("artifact_ref", "")),
        task_name=str(raw["task_name"]),
        question_kind=cast(QuestionKind, str(raw["question_kind"])),
        model=str(raw.get("model", "")),
        model_version=str(raw.get("model_version", "")),
        server_build=str(raw.get("server_build", "")),
        debias=int(raw.get("debias", 1)),
        probabilities=probs,
        predicted_label=str(raw.get("predicted_label", "")),
        raw_label=str(raw.get("raw_label", "")),
        confidence=float(raw["confidence"]),
        abstained=bool(raw["abstained"]),
        route=str(raw.get("route", "")),
        route_reasons=reasons,
        latency_ms=float(raw.get("latency_ms", 0.0)),
        cache_scope=validate_cache_scope(str(raw["cache_scope"])),
        p_yes=float(p_yes) if isinstance(p_yes, (int, float)) else None,
        expected_score=float(expected_score) if isinstance(expected_score, (int, float)) else None,
        pr_head_sha=str(pr_head_sha) if isinstance(pr_head_sha, str) else None,
        file_path=str(file_path) if isinstance(file_path, str) else None,
    )


def _serialize_outcome(record: OutcomeRecord) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "outcome_id": record.outcome_id,
        "recorded_at": record.recorded_at,
        "content_hash": record.content_hash,
        "artifact_ref": record.artifact_ref,
        "task_name": record.task_name,
        "observed_label": record.observed_label,
        "source": record.source,
        "provenance": record.provenance,
        "cache_scope": validate_cache_scope(record.cache_scope.value).value,
    }
    if record.pr_head_sha is not None:
        payload["pr_head_sha"] = record.pr_head_sha
    if record.file_path is not None:
        payload["file_path"] = record.file_path
    return payload


def _deserialize_outcome(raw: dict[str, Any]) -> OutcomeRecord:
    pr_head_sha = raw.get("pr_head_sha")
    file_path = raw.get("file_path")
    return OutcomeRecord(
        outcome_id=str(raw["outcome_id"]),
        recorded_at=str(raw["recorded_at"]),
        content_hash=str(raw.get("content_hash", "")),
        artifact_ref=str(raw.get("artifact_ref", "")),
        task_name=str(raw["task_name"]),
        observed_label=str(raw["observed_label"]),
        source=cast(OutcomeSource, str(raw["source"])),
        provenance=str(raw["provenance"]),
        cache_scope=validate_cache_scope(str(raw["cache_scope"])),
        pr_head_sha=str(pr_head_sha) if isinstance(pr_head_sha, str) else None,
        file_path=str(file_path) if isinstance(file_path, str) else None,
    )


class FsClassificationTelemetryStore:
    """Append-only cache_scope-partitioned JSONL store implementing ClassificationTelemetryPort."""

    def __init__(self, state_dir: Path | None = None) -> None:
        self._root = state_dir if state_dir is not None else default_telemetry_state_dir()

    @property
    def root(self) -> Path:
        """Return the root directory of this telemetry store."""
        return self._root

    def _scope_dir(self, cache_scope: CacheScope) -> Path:
        segments = scope_storage_subpath(cache_scope)
        return self._root.joinpath(*segments)

    def _append_line(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(payload, sort_keys=True) + "\n"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()

    def _read_lines(self, path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        entries: list[dict[str, Any]] = []
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                entries.append(cast(dict[str, Any], parsed))
        return entries

    def append_classification(self, record: ClassificationRecord) -> None:
        """Append one ClassificationRecord to its exact cache_scope JSONL file."""
        path = self._scope_dir(record.cache_scope) / "classifications.jsonl"
        self._append_line(path, _serialize_classification(record))

    def read_classifications(self, cache_scope: CacheScope) -> tuple[ClassificationRecord, ...]:
        """Read all ClassificationRecords from the exact cache_scope partition."""
        path = self._scope_dir(cache_scope) / "classifications.jsonl"
        return tuple(_deserialize_classification(item) for item in self._read_lines(path))

    def append_outcome(self, record: OutcomeRecord) -> None:
        """Append one OutcomeRecord to its exact cache_scope JSONL file."""
        path = self._scope_dir(record.cache_scope) / "outcomes.jsonl"
        self._append_line(path, _serialize_outcome(record))

    def read_outcomes(self, cache_scope: CacheScope) -> tuple[OutcomeRecord, ...]:
        """Read all OutcomeRecords from the exact cache_scope partition."""
        path = self._scope_dir(cache_scope) / "outcomes.jsonl"
        return tuple(_deserialize_outcome(item) for item in self._read_lines(path))
