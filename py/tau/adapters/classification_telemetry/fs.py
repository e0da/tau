"""Append-only cache_scope-isolated JSONL store for classification telemetry (#596)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

from tau.contracts.classification import CacheScope, QuestionKind
from tau.contracts.classification_telemetry import (
    ClassificationRecord,
    ClassificationTelemetryConfig,
    OutcomeRecord,
    OutcomeSource,
)
from tau.contracts.process import Process

_SAFE_SCOPE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def _validate_scope(raw: str) -> CacheScope:
    value = raw.strip()
    if value in {"public", "principal"}:
        return CacheScope(value)
    if value.startswith("private:"):
        name = value.removeprefix("private:")
        if _SAFE_SCOPE_RE.match(name):
            return CacheScope(value)
    raise ValueError(
        f"invalid cache_scope {raw!r}: expected 'public', 'principal', or 'private:<slug>'"
    )


def _scope_segments(cache_scope: CacheScope) -> tuple[str, ...]:
    validated = _validate_scope(cache_scope.value)
    if validated.value in {"public", "principal"}:
        return (validated.value,)
    return ("private", validated.value.removeprefix("private:"))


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
        "cache_scope": _validate_scope(record.cache_scope.value).value,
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
        cache_scope=_validate_scope(str(raw["cache_scope"])),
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
        "cache_scope": _validate_scope(record.cache_scope.value).value,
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
        cache_scope=_validate_scope(str(raw["cache_scope"])),
        pr_head_sha=str(pr_head_sha) if isinstance(pr_head_sha, str) else None,
        file_path=str(file_path) if isinstance(file_path, str) else None,
    )


class FsClassificationTelemetry:
    """Append-only cache_scope-partitioned JSONL store implementing ClassificationTelemetryPort."""

    def __init__(self, state_dir: Path | None = None) -> None:
        self._root = state_dir if state_dir is not None else default_telemetry_state_dir()

    @property
    def root(self) -> Path:
        """Return the root directory of this telemetry store."""
        return self._root

    def _scope_dir(self, cache_scope: CacheScope) -> Path:
        segments = _scope_segments(cache_scope)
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


FsClassificationTelemetryStore = FsClassificationTelemetry

validate_scope = _validate_scope
serialize_classification = _serialize_classification
deserialize_classification = _deserialize_classification
serialize_outcome = _serialize_outcome
deserialize_outcome = _deserialize_outcome


class CueValidationError(ValueError):
    """Raised when telemetry CUE export or schema validation fails."""


DEFAULT_TELEMETRY_SCHEMA = Path("schemas/classification_telemetry.cue")
DEFAULT_TELEMETRY_CONFIG = Path("config/telemetry/default.cue")


def _resolve_schema(schema_path: Path | None, root: Path) -> Path:
    if schema_path is not None:
        return schema_path if schema_path.is_absolute() else root / schema_path
    candidate = root / DEFAULT_TELEMETRY_SCHEMA
    if candidate.is_file():
        return candidate
    for parent in root.parents:
        found = parent / DEFAULT_TELEMETRY_SCHEMA
        if found.is_file():
            return found
    return candidate


def _resolve_cue_file(path: Path, work_root: Path) -> tuple[Path, Path]:
    resolved = path if path.is_absolute() else work_root / path
    if resolved.is_file() or path.is_absolute():
        return resolved, work_root
    for parent in work_root.parents:
        candidate = parent / path
        if candidate.is_file():
            return candidate, parent
    return resolved, work_root


def load_telemetry_config(
    path: Path = DEFAULT_TELEMETRY_CONFIG,
    *,
    process: Process,
    schema_path: Path | None = None,
    root: Path | None = None,
) -> ClassificationTelemetryConfig:
    """Load and CUE-validate a #ClassificationTelemetryConfig instance from disk."""
    work_root = root if root is not None else Path.cwd()
    resolved_file, work_root = _resolve_cue_file(path, work_root)
    if not resolved_file.is_file():
        raise CueValidationError(f"CUE file not found: {resolved_file}")
    resolved_schema = _resolve_schema(schema_path, work_root)
    if not resolved_schema.is_file():
        raise CueValidationError(f"Telemetry schema not found: {resolved_schema}")

    exported = process.run(("cue", "export", str(resolved_file), "--out", "json"), cwd=work_root)
    if exported.status != 0:
        detail = exported.err.strip() or exported.out.strip()
        raise CueValidationError(f"{resolved_file.name}: CUE export failed:\n{detail}")

    vet = process.run(
        (
            "cue",
            "vet",
            "-c",
            "-d",
            "#ClassificationTelemetryConfig",
            str(resolved_schema),
            "json:",
            "-",
        ),
        cwd=work_root,
        stdin=exported.stdout,
    )
    if vet.status != 0:
        detail = vet.err.strip() or vet.out.strip()
        raise CueValidationError(
            f"{resolved_file.name}: CUE schema validation against "
            f"#ClassificationTelemetryConfig failed:\n{detail}"
        )

    payload = json.loads(exported.out)
    if not isinstance(payload, dict):
        raise CueValidationError(f"{resolved_file.name}: expected CUE object, got {type(payload)}")
    raw = cast(dict[str, object], payload)
    return ClassificationTelemetryConfig(
        default_cache_scope=_validate_scope(str(raw.get("default_cache_scope", "public"))),
        min_calibration_samples=int(str(raw.get("min_calibration_samples", 20))),
        drift_agreement_floor=float(str(raw.get("drift_agreement_floor", 0.85))),
        drift_abstention_delta_max=float(str(raw.get("drift_abstention_delta_max", 0.15))),
        enabled=bool(raw.get("enabled", True)),
    )
