"""Typed contracts and outbound ledger port for the TEP-12 Assurance Control Loop (e0da/tau#633)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files
from pathlib import Path
from typing import Protocol


class K3Verdict(StrEnum):
    """Three-valued Kleene (K3) assurance gate verdict."""

    PASS = "pass"  # noqa: S105
    FAIL = "fail"
    ABSTAIN = "abstain"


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


def _coerce_k3_verdict(value: K3Verdict | str) -> K3Verdict:
    if isinstance(value, K3Verdict):
        return value
    try:
        return K3Verdict(value)
    except ValueError as exc:
        raise ValueError(f"Invalid K3 verdict: {value!r}") from exc


def _validate_propensity(value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"propensity must be finite and in (0.0, 1.0], got {value!r}")
    if not math.isfinite(value) or value <= 0.0 or value > 1.0:
        raise ValueError(f"propensity must be finite and in (0.0, 1.0], got {value!r}")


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
        if type(self.is_defect) is not bool:
            raise ValueError(f"is_defect must be a bool, got {self.is_defect!r}")
        _validate_propensity(self.propensity)

    @property
    def dedup_key(self) -> tuple[str, TruthLabelKind, str]:
        """Canonical deduplication key for idempotent truth-label ingestion."""
        return (self.subject_id, self.kind, self.event_id)


@dataclass(frozen=True, slots=True)
class GateEvaluationRecord:
    """Paired gate verdict and ground-truth outcome for one evaluated subject."""

    subject_id: str
    verdict: K3Verdict
    actual_defect: bool

    def __post_init__(self) -> None:
        if not self.subject_id.strip():
            raise ValueError("subject_id must be non-empty")
        if type(self.actual_defect) is not bool:
            raise ValueError(f"actual_defect must be a bool, got {self.actual_defect!r}")
        object.__setattr__(self, "verdict", _coerce_k3_verdict(self.verdict))


class AssuranceLedgerError(RuntimeError):
    """Raised when reading, validating, or appending an assurance ledger fails."""

    def __init__(self, reason: str, *, line_number: int | None = None) -> None:
        self.reason = reason
        self.line_number = line_number
        prefix = f"line {line_number}: " if line_number is not None else ""
        super().__init__(f"assurance ledger error ({prefix}{reason})")


class AssuranceLedger(Protocol):
    """Outbound port for durable append-only assurance truth-label and evaluation ledgers."""

    def append_truth_label(self, event: TruthLabelEvent) -> None: ...

    def load_truth_labels(self) -> tuple[TruthLabelEvent, ...]: ...

    def append_evaluation(self, record: GateEvaluationRecord) -> None: ...

    def load_evaluations(self) -> tuple[GateEvaluationRecord, ...]: ...


def assurance_schema_text() -> str:
    bundled = files("tau").joinpath("_schemas", "assurance.cue")
    if bundled.is_file():
        return bundled.read_text(encoding="utf-8")
    repo_schema = Path(__file__).resolve().parents[3] / "schemas" / "assurance.cue"
    return repo_schema.read_text(encoding="utf-8")
