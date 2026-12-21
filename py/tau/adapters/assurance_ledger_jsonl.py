"""Crash-safe append-only JSONL adapter for the assurance control-loop ledger (e0da/tau#633)."""

from __future__ import annotations

import fcntl
import json
import math
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from tau.adapters.fsync import fsync as default_fsync
from tau.contracts.assurance import (
    AssuranceLedgerError,
    GateEvaluationRecord,
    K3Verdict,
    TruthLabelEvent,
    TruthLabelKind,
)

_RECORD_TYPE_TRUTH_LABEL = "truth_label"
_RECORD_TYPE_EVALUATION = "evaluation"
_VALID_TRUTH_LABEL_KINDS: frozenset[str] = frozenset(kind.value for kind in TruthLabelKind)
_VALID_VERDICTS: frozenset[str] = frozenset(verdict.value for verdict in K3Verdict)


def _reject_json_constant(token: str) -> object:
    raise ValueError(f"non-finite JSON constant {token!r}")


def _validate_non_empty_str(
    value: object,
    field: str,
    *,
    line_number: int | None = None,
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AssuranceLedgerError(
            f"field {field!r} must be a non-empty string",
            line_number=line_number,
        )
    return value


def _validate_str(
    value: object,
    field: str,
    *,
    line_number: int | None = None,
) -> str:
    if not isinstance(value, str):
        raise AssuranceLedgerError(
            f"field {field!r} must be a string, got {value!r}",
            line_number=line_number,
        )
    return value


def _validate_bool(
    value: object,
    field: str,
    *,
    line_number: int | None = None,
) -> bool:
    if not isinstance(value, bool):
        raise AssuranceLedgerError(
            f"field {field!r} must be a boolean, got {value!r}",
            line_number=line_number,
        )
    return value


def _validate_propensity(
    value: object,
    *,
    line_number: int | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AssuranceLedgerError(
            f"field 'propensity' must be a finite number in (0.0, 1.0], got {value!r}",
            line_number=line_number,
        )
    propensity = float(value)
    if not math.isfinite(propensity) or propensity <= 0.0 or propensity > 1.0:
        raise AssuranceLedgerError(
            f"field 'propensity' must be a finite number in (0.0, 1.0], got {value!r}",
            line_number=line_number,
        )
    return propensity


def _encode_json_line(record: dict[str, object]) -> bytes:
    try:
        serialized = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise AssuranceLedgerError(f"failed to serialize ledger record: {exc}") from exc
    return (serialized + "\n").encode("utf-8")


def _serialize_truth_label(event: TruthLabelEvent) -> bytes:
    event_id = _validate_non_empty_str(event.event_id, "event_id")
    subject_id = _validate_non_empty_str(event.subject_id, "subject_id")
    if type(event.kind) is not TruthLabelKind or event.kind.value not in _VALID_TRUTH_LABEL_KINDS:
        raise AssuranceLedgerError(f"invalid truth label kind: {event.kind!r}")
    recorded_at = _validate_non_empty_str(event.recorded_at, "recorded_at")
    is_defect = _validate_bool(event.is_defect, "is_defect")
    propensity = _validate_propensity(event.propensity)
    source_ref = _validate_str(event.source_ref, "source_ref")
    record: dict[str, object] = {
        "event_id": event_id,
        "is_defect": is_defect,
        "kind": event.kind.value,
        "propensity": propensity,
        "record_type": _RECORD_TYPE_TRUTH_LABEL,
        "recorded_at": recorded_at,
        "source_ref": source_ref,
        "subject_id": subject_id,
    }
    return _encode_json_line(record)


def _serialize_evaluation(record: GateEvaluationRecord) -> bytes:
    subject_id = _validate_non_empty_str(record.subject_id, "subject_id")
    if type(record.verdict) is not K3Verdict or record.verdict.value not in _VALID_VERDICTS:
        raise AssuranceLedgerError(f"invalid K3 verdict: {record.verdict!r}")
    actual_defect = _validate_bool(record.actual_defect, "actual_defect")
    payload: dict[str, object] = {
        "actual_defect": actual_defect,
        "record_type": _RECORD_TYPE_EVALUATION,
        "subject_id": subject_id,
        "verdict": record.verdict.value,
    }
    return _encode_json_line(payload)


def _parse_truth_label_mapping(
    mapping: dict[str, object],
    line_number: int,
) -> TruthLabelEvent:
    event_id = _validate_non_empty_str(mapping.get("event_id"), "event_id", line_number=line_number)
    subject_id = _validate_non_empty_str(
        mapping.get("subject_id"), "subject_id", line_number=line_number
    )
    kind_raw = _validate_non_empty_str(mapping.get("kind"), "kind", line_number=line_number)
    if kind_raw not in _VALID_TRUTH_LABEL_KINDS:
        raise AssuranceLedgerError(
            f"unknown truth label kind {kind_raw!r}",
            line_number=line_number,
        )
    recorded_at = _validate_non_empty_str(
        mapping.get("recorded_at"), "recorded_at", line_number=line_number
    )
    is_defect = _validate_bool(mapping.get("is_defect"), "is_defect", line_number=line_number)
    propensity = _validate_propensity(mapping.get("propensity"), line_number=line_number)
    source_ref = mapping.get("source_ref", "")
    if not isinstance(source_ref, str):
        raise AssuranceLedgerError(
            "field 'source_ref' must be a string",
            line_number=line_number,
        )
    return TruthLabelEvent(
        event_id=event_id,
        subject_id=subject_id,
        kind=TruthLabelKind(kind_raw),
        recorded_at=recorded_at,
        is_defect=is_defect,
        propensity=propensity,
        source_ref=source_ref,
    )


def _parse_evaluation_mapping(
    mapping: dict[str, object],
    line_number: int,
) -> GateEvaluationRecord:
    subject_id = _validate_non_empty_str(
        mapping.get("subject_id"), "subject_id", line_number=line_number
    )
    verdict_raw = _validate_non_empty_str(
        mapping.get("verdict"), "verdict", line_number=line_number
    )
    if verdict_raw not in _VALID_VERDICTS:
        raise AssuranceLedgerError(
            f"unknown K3 verdict {verdict_raw!r}",
            line_number=line_number,
        )
    actual_defect = _validate_bool(
        mapping.get("actual_defect"), "actual_defect", line_number=line_number
    )
    return GateEvaluationRecord(
        subject_id=subject_id,
        verdict=K3Verdict(verdict_raw),
        actual_defect=actual_defect,
    )


def _parse_line(
    raw_line: bytes,
    line_number: int,
) -> TruthLabelEvent | GateEvaluationRecord:
    if not raw_line.endswith(b"\n"):
        raise AssuranceLedgerError(
            "truncated line missing trailing newline",
            line_number=line_number,
        )
    try:
        decoded = raw_line.decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError as exc:
        raise AssuranceLedgerError(
            f"invalid UTF-8: {exc.reason}",
            line_number=line_number,
        ) from exc
    if not decoded:
        raise AssuranceLedgerError("empty ledger line", line_number=line_number)
    try:
        parsed: object = json.loads(decoded, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise AssuranceLedgerError(
            f"malformed JSON: {exc}",
            line_number=line_number,
        ) from exc
    if not isinstance(parsed, dict):
        raise AssuranceLedgerError(
            "ledger line must be a JSON object",
            line_number=line_number,
        )
    mapping = cast(dict[str, object], parsed)
    record_type = _validate_non_empty_str(
        mapping.get("record_type"), "record_type", line_number=line_number
    )
    if record_type == _RECORD_TYPE_TRUTH_LABEL:
        return _parse_truth_label_mapping(mapping, line_number)
    if record_type == _RECORD_TYPE_EVALUATION:
        return _parse_evaluation_mapping(mapping, line_number)
    raise AssuranceLedgerError(
        f"unknown record_type {record_type!r}",
        line_number=line_number,
    )


class JsonlAssuranceLedger:
    """Crash-safe append-only JSONL adapter implementing ``AssuranceLedger``."""

    def __init__(self, path: Path, *, fsync: Callable[[int], None] = default_fsync) -> None:
        self._path = path
        self._fsync = fsync

    @property
    def path(self) -> Path:
        return self._path

    @property
    def _lock_path(self) -> Path:
        return self._path.with_suffix(self._path.suffix + ".lock")

    @contextmanager
    def _locked(self, *, exclusive: bool) -> Generator[None]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        with self._lock_path.open("a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), mode)
            try:
                yield
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def _ensure_not_directory(self) -> None:
        if self._path.exists() and (self._path.is_dir() or not self._path.is_file()):
            raise AssuranceLedgerError(f"ledger path is not a file: {self._path}")

    def _append_encoded(self, encoded: bytes) -> None:
        self._ensure_not_directory()
        try:
            with self._locked(exclusive=True), self._path.open("ab") as fh:
                fh.write(encoded)
                fh.flush()
                self._fsync(fh.fileno())
        except OSError as exc:
            raise AssuranceLedgerError(f"failed to append ledger {self._path}: {exc}") from exc

    def _read_all_records_locked(self) -> tuple[TruthLabelEvent | GateEvaluationRecord, ...]:
        if not self._path.exists():
            return ()
        self._ensure_not_directory()
        try:
            with self._locked(exclusive=False):
                raw = self._path.read_bytes()
        except OSError as exc:
            raise AssuranceLedgerError(f"failed to read ledger {self._path}: {exc}") from exc
        raw_lines = raw.splitlines(keepends=True)
        return tuple(
            _parse_line(raw_line, line_number)
            for line_number, raw_line in enumerate(raw_lines, start=1)
        )

    def append_truth_label(self, event: TruthLabelEvent) -> None:
        """Atomically append one newline-terminated JSONL truth-label event and fsync it."""
        encoded = _serialize_truth_label(event)
        self._append_encoded(encoded)

    def load_truth_labels(self) -> tuple[TruthLabelEvent, ...]:
        """Load all truth-label events in order, failing closed on any corrupt line."""
        return tuple(
            record
            for record in self._read_all_records_locked()
            if isinstance(record, TruthLabelEvent)
        )

    def append_evaluation(self, record: GateEvaluationRecord) -> None:
        """Atomically append one newline-terminated JSONL evaluation record and fsync it."""
        encoded = _serialize_evaluation(record)
        self._append_encoded(encoded)

    def load_evaluations(self) -> tuple[GateEvaluationRecord, ...]:
        """Load all gate evaluation records in order, failing closed on any corrupt line."""
        return tuple(
            record
            for record in self._read_all_records_locked()
            if isinstance(record, GateEvaluationRecord)
        )
