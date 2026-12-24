"""Pure domain model for span-level decision scorecards and PR readiness gates (#730)."""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

DecisionStatus = Literal["resolved", "unresolved", "waived"]
DecisionKind = Literal["requirement", "decision", "inference", "assumption"]
ScorecardFormat = Literal["json", "toml"]

VALID_STATUSES: frozenset[str] = frozenset({"resolved", "unresolved", "waived"})
VALID_KINDS: frozenset[str] = frozenset({"requirement", "decision", "inference", "assumption"})

DEFAULT_SCORECARD_RELATIVE_PATH = ".tau/decision-scorecard.json"

_SPAN_KEYS: frozenset[str] = frozenset({"path", "start_line", "end_line", "symbol"})
_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "summary",
        "kind",
        "status",
        "spans",
        "provenance",
        "waiver_reason",
        "question",
        "context",
    }
)
_SCORECARD_KEYS: frozenset[str] = frozenset({"version", "decisions"})


class DecisionScorecardError(ValueError):
    """Raised when a decision scorecard is malformed or violates provenance invariants."""


@dataclass(frozen=True)
class CodeSpan:
    """A relative repository code span referenced by a decision record."""

    path: str
    start_line: int | None = None
    end_line: int | None = None
    symbol: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path}
        if self.start_line is not None:
            out["start_line"] = self.start_line
        if self.end_line is not None:
            out["end_line"] = self.end_line
        if self.symbol is not None:
            out["symbol"] = self.symbol
        return out

    def format_location(self) -> str:
        loc = self.path
        if self.start_line is not None and self.end_line is not None:
            loc = f"{loc}:{self.start_line}-{self.end_line}"
        elif self.start_line is not None:
            loc = f"{loc}:{self.start_line}"
        if self.symbol:
            loc = f"{loc} ({self.symbol})"
        return loc


@dataclass(frozen=True)
class DecisionRecord:
    """A single span-level decision with status and provenance or waiver metadata."""

    id: str
    summary: str
    kind: DecisionKind
    status: DecisionStatus
    spans: tuple[CodeSpan, ...]
    provenance: str | None = None
    waiver_reason: str | None = None
    question: str | None = None
    context: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "summary": self.summary,
            "kind": self.kind,
            "status": self.status,
            "spans": [span.to_dict() for span in self.spans],
        }
        if self.provenance is not None:
            out["provenance"] = self.provenance
        if self.waiver_reason is not None:
            out["waiver_reason"] = self.waiver_reason
        if self.question is not None:
            out["question"] = self.question
        if self.context is not None:
            out["context"] = self.context
        return out


@dataclass(frozen=True)
class DecisionScorecard:
    """Validated collection of span-level decision records."""

    version: int
    decisions: tuple[DecisionRecord, ...]


@dataclass(frozen=True)
class DecisionScorecardSummary:
    """Deterministic readiness evaluation for a decision scorecard."""

    ready: bool
    total: int
    resolved: int
    waived: int
    unresolved: int
    blocked_ids: tuple[str, ...]
    blocked_decisions: tuple[DecisionRecord, ...]
    evaluated_decisions: tuple[DecisionRecord, ...]
    touched_paths: tuple[str, ...] | None = None


def detect_scorecard_format(filename: str) -> ScorecardFormat:
    """Infer scorecard serialization format from a filename suffix."""
    lower = filename.lower()
    if lower.endswith(".json"):
        return "json"
    if lower.endswith(".toml"):
        return "toml"
    raise DecisionScorecardError(
        f"unsupported scorecard file format for {filename!r}; expected .json or .toml"
    )


def _normalize_rel_path(raw: Any, *, field: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise DecisionScorecardError(f"{field} must be a non-empty relative path")
    if "\\" in raw:
        raise DecisionScorecardError(f"{field} must use forward slashes: {raw!r}")
    if raw.startswith("/"):
        raise DecisionScorecardError(f"{field} must be a relative path, not absolute: {raw!r}")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts:
        raise DecisionScorecardError(f"{field} must not be empty: {raw!r}")
    if any(part == ".." for part in parts):
        raise DecisionScorecardError(f"{field} must not contain '..' path traversal: {raw!r}")
    return "/".join(parts)


def _require_non_empty_str(mapping: Mapping[str, Any], key: str, *, ctx: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise DecisionScorecardError(f"{ctx}: '{key}' must be a non-empty string")
    return val.strip()


def _optional_non_empty_str(mapping: Mapping[str, Any], key: str, *, ctx: str) -> str | None:
    if key not in mapping or mapping[key] is None:
        return None
    val = mapping[key]
    if not isinstance(val, str) or not val.strip():
        raise DecisionScorecardError(f"{ctx}: '{key}' must be a non-empty string when provided")
    return val.strip()


def _optional_positive_int(mapping: Mapping[str, Any], key: str, *, ctx: str) -> int | None:
    if key not in mapping or mapping[key] is None:
        return None
    val = mapping[key]
    if isinstance(val, bool) or not isinstance(val, int) or val < 1:
        raise DecisionScorecardError(f"{ctx}: '{key}' must be an integer >= 1")
    return val


def _parse_span(raw: Any, *, ctx: str) -> CodeSpan:
    if not isinstance(raw, Mapping):
        raise DecisionScorecardError(f"{ctx}: span must be an object")
    raw_map = cast(Mapping[str, Any], raw)
    unknown = set(raw_map.keys()) - _SPAN_KEYS
    if unknown:
        raise DecisionScorecardError(f"{ctx}: unknown span fields: {sorted(unknown)}")
    path = _normalize_rel_path(raw_map.get("path", ""), field=f"{ctx}.path")
    start_line = _optional_positive_int(raw_map, "start_line", ctx=ctx)
    end_line = _optional_positive_int(raw_map, "end_line", ctx=ctx)
    if start_line is not None and end_line is not None and end_line < start_line:
        raise DecisionScorecardError(
            f"{ctx}: end_line ({end_line}) must be >= start_line ({start_line})"
        )
    symbol = _optional_non_empty_str(raw_map, "symbol", ctx=ctx)
    return CodeSpan(path=path, start_line=start_line, end_line=end_line, symbol=symbol)


def _parse_record(raw: Any, *, index: int) -> DecisionRecord:
    ctx = f"decisions[{index}]"
    if not isinstance(raw, Mapping):
        raise DecisionScorecardError(f"{ctx}: decision record must be an object")
    raw_map = cast(Mapping[str, Any], raw)
    unknown = set(raw_map.keys()) - _RECORD_KEYS
    if unknown:
        raise DecisionScorecardError(f"{ctx}: unknown decision fields: {sorted(unknown)}")

    record_id = _require_non_empty_str(raw_map, "id", ctx=ctx)
    summary = _require_non_empty_str(raw_map, "summary", ctx=ctx)

    kind_raw = raw_map.get("kind")
    if not isinstance(kind_raw, str) or kind_raw not in VALID_KINDS:
        raise DecisionScorecardError(
            f"{ctx} ({record_id}): invalid kind {kind_raw!r}; expected one of {sorted(VALID_KINDS)}"
        )
    kind = cast(DecisionKind, kind_raw)

    status_raw = raw_map.get("status")
    if not isinstance(status_raw, str) or status_raw not in VALID_STATUSES:
        raise DecisionScorecardError(
            f"{ctx} ({record_id}): invalid status {status_raw!r}; "
            f"expected one of {sorted(VALID_STATUSES)}"
        )
    status = cast(DecisionStatus, status_raw)

    spans_raw = raw_map.get("spans")
    if not isinstance(spans_raw, list) or not spans_raw:
        raise DecisionScorecardError(f"{ctx} ({record_id}): 'spans' must be a non-empty list")
    spans_list = cast(list[Any], spans_raw)
    spans = tuple(
        _parse_span(span, ctx=f"{ctx} ({record_id}).spans[{s_idx}]")
        for s_idx, span in enumerate(spans_list)
    )

    provenance = _optional_non_empty_str(raw_map, "provenance", ctx=f"{ctx} ({record_id})")
    waiver_reason = _optional_non_empty_str(raw_map, "waiver_reason", ctx=f"{ctx} ({record_id})")
    question = _optional_non_empty_str(raw_map, "question", ctx=f"{ctx} ({record_id})")
    context = _optional_non_empty_str(raw_map, "context", ctx=f"{ctx} ({record_id})")

    if status == "resolved" and provenance is None:
        raise DecisionScorecardError(
            f"{ctx} ({record_id}): status 'resolved' requires a non-empty 'provenance'"
        )
    if status == "waived" and waiver_reason is None:
        raise DecisionScorecardError(
            f"{ctx} ({record_id}): status 'waived' requires a non-empty 'waiver_reason'"
        )

    return DecisionRecord(
        id=record_id,
        summary=summary,
        kind=kind,
        status=status,
        spans=spans,
        provenance=provenance,
        waiver_reason=waiver_reason,
        question=question,
        context=context,
    )


def parse_decision_scorecard_data(data: Any) -> DecisionScorecard:
    """Validate and construct a DecisionScorecard from parsed JSON/TOML data."""
    if not isinstance(data, Mapping):
        raise DecisionScorecardError("decision scorecard root must be an object")
    data_map = cast(Mapping[str, Any], data)
    unknown = set(data_map.keys()) - _SCORECARD_KEYS
    if unknown:
        raise DecisionScorecardError(f"unknown scorecard fields: {sorted(unknown)}")

    version = data_map.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise DecisionScorecardError("'version' must be an integer >= 1")

    decisions_raw = data_map.get("decisions")
    if not isinstance(decisions_raw, list):
        raise DecisionScorecardError("'decisions' must be a list")
    decisions_list = cast(list[Any], decisions_raw)

    records: list[DecisionRecord] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(decisions_list):
        record = _parse_record(item, index=idx)
        if record.id in seen_ids:
            raise DecisionScorecardError(f"duplicate decision id: {record.id!r}")
        seen_ids.add(record.id)
        records.append(record)

    return DecisionScorecard(version=version, decisions=tuple(records))


def parse_decision_scorecard(
    raw_text: str,
    *,
    fmt: ScorecardFormat = "json",
) -> DecisionScorecard:
    """Parse and validate a JSON or TOML decision scorecard fail-closed."""
    try:
        if fmt == "json":
            data = json.loads(raw_text)
        elif fmt == "toml":
            data = tomllib.loads(raw_text)
        else:
            raise DecisionScorecardError(f"unsupported scorecard format: {fmt!r}")
    except DecisionScorecardError:
        raise
    except (json.JSONDecodeError, tomllib.TOMLDecodeError, ValueError) as exc:
        raise DecisionScorecardError(f"malformed {fmt} scorecard: {exc}") from exc
    return parse_decision_scorecard_data(data)


def evaluate_decision_scorecard(
    scorecard: DecisionScorecard,
    *,
    touched_paths: Sequence[str] | None = None,
) -> DecisionScorecardSummary:
    """Evaluate PR readiness for a decision scorecard, optionally scoped to touched paths."""
    normalized_touched: tuple[str, ...] | None = None
    if touched_paths is not None:
        normalized_set = {
            _normalize_rel_path(path, field="touched_paths") for path in touched_paths
        }
        normalized_touched = tuple(sorted(normalized_set))
        in_scope = tuple(
            rec
            for rec in scorecard.decisions
            if any(span.path in normalized_set for span in rec.spans)
        )
    else:
        in_scope = scorecard.decisions

    resolved = sum(1 for rec in in_scope if rec.status == "resolved")
    waived = sum(1 for rec in in_scope if rec.status == "waived")
    blocked = tuple(rec for rec in in_scope if rec.status == "unresolved")
    blocked_ids = tuple(rec.id for rec in blocked)

    return DecisionScorecardSummary(
        ready=len(blocked) == 0,
        total=len(in_scope),
        resolved=resolved,
        waived=waived,
        unresolved=len(blocked),
        blocked_ids=blocked_ids,
        blocked_decisions=blocked,
        evaluated_decisions=in_scope,
        touched_paths=normalized_touched,
    )


def render_decision_scorecard_text(summary: DecisionScorecardSummary) -> str:
    """Render a deterministic plain-language Markdown/text readiness report."""
    status_label = "READY" if summary.ready else "BLOCKED"
    lines = [
        f"Decision Scorecard: {status_label}",
        (
            f"Total: {summary.total} | Resolved: {summary.resolved} | "
            f"Waived: {summary.waived} | Unresolved: {summary.unresolved}"
        ),
    ]
    if summary.touched_paths is not None:
        scope = ", ".join(summary.touched_paths) if summary.touched_paths else "(none)"
        lines.append(f"Scope paths: {scope}")
    if summary.blocked_decisions:
        lines.append("")
        lines.append("Blocked by unresolved decisions:")
        for rec in summary.blocked_decisions:
            span_text = ", ".join(span.format_location() for span in rec.spans)
            lines.append(f"- [{rec.id}] ({rec.kind}) {rec.summary}")
            lines.append(f"  Spans: {span_text}")
            if rec.question:
                lines.append(f"  Question: {rec.question}")
            if rec.context:
                lines.append(f"  Context: {rec.context}")
    return "\n".join(lines)


def render_decision_scorecard_json(summary: DecisionScorecardSummary) -> str:
    """Render a deterministic JSON readiness report."""
    payload: dict[str, Any] = {
        "ready": summary.ready,
        "total": summary.total,
        "resolved": summary.resolved,
        "waived": summary.waived,
        "unresolved": summary.unresolved,
        "blocked_ids": list(summary.blocked_ids),
        "blocked_decisions": [rec.to_dict() for rec in summary.blocked_decisions],
        "touched_paths": list(summary.touched_paths) if summary.touched_paths is not None else None,
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def empty_decision_scorecard(version: int = 1) -> DecisionScorecard:
    """Return an empty validated decision scorecard."""
    if isinstance(version, bool) or version < 1:
        raise DecisionScorecardError("version must be an integer >= 1")
    return DecisionScorecard(version=version, decisions=())


def _parse_line_spec(line_part: str, *, spec: str) -> tuple[int, int | None]:
    if "-" in line_part:
        start_s, end_s = line_part.split("-", 1)
        try:
            return int(start_s), int(end_s)
        except ValueError as exc:
            raise DecisionScorecardError(f"invalid line range in span spec {spec!r}") from exc
    try:
        return int(line_part), None
    except ValueError as exc:
        raise DecisionScorecardError(f"invalid line number in span spec {spec!r}") from exc


def parse_code_span_spec(spec: str) -> CodeSpan:
    """Parse a CLI code span spec of the form ``path[:start[-end]][@symbol]``."""
    raw = spec.strip()
    if not raw:
        raise DecisionScorecardError("span spec must be a non-empty string")
    payload: dict[str, Any] = {}
    if "@" in raw:
        raw, sym_part = raw.rsplit("@", 1)
        sym_part = sym_part.strip()
        if not sym_part:
            raise DecisionScorecardError(f"span spec has empty symbol: {spec!r}")
        payload["symbol"] = sym_part
    if ":" in raw:
        raw, line_part = raw.rsplit(":", 1)
        start_line, end_line = _parse_line_spec(line_part, spec=spec)
        payload["start_line"] = start_line
        if end_line is not None:
            payload["end_line"] = end_line
    payload["path"] = raw
    return _parse_span(payload, ctx="<cli>")


def resolve_decision_record(
    scorecard: DecisionScorecard,
    *,
    decision_id: str,
    status: DecisionStatus = "resolved",
    provenance: str | None = None,
    waiver_reason: str | None = None,
) -> DecisionScorecard:
    """Update the status and provenance/waiver of an existing decision record."""
    target_id = decision_id.strip()
    if not target_id:
        raise DecisionScorecardError("decision_id must be a non-empty string")
    if status not in VALID_STATUSES:
        raise DecisionScorecardError(
            f"invalid status {status!r}; expected one of {sorted(VALID_STATUSES)}"
        )

    found = False
    updated_records: list[dict[str, Any]] = []
    for rec in scorecard.decisions:
        rec_dict = rec.to_dict()
        if rec.id == target_id:
            found = True
            rec_dict["status"] = status
            if provenance is not None:
                rec_dict["provenance"] = provenance
            if waiver_reason is not None:
                rec_dict["waiver_reason"] = waiver_reason
        updated_records.append(rec_dict)

    if not found:
        raise DecisionScorecardError(f"decision id not found: {target_id!r}")

    return parse_decision_scorecard_data(
        {"version": scorecard.version, "decisions": updated_records}
    )


def upsert_decision_record(  # noqa: PLR0913
    scorecard: DecisionScorecard,
    *,
    decision_id: str,
    summary: str,
    kind: DecisionKind,
    status: DecisionStatus,
    spans: Sequence[CodeSpan],
    provenance: str | None = None,
    waiver_reason: str | None = None,
    question: str | None = None,
    context: str | None = None,
) -> DecisionScorecard:
    """Insert or replace a decision record in a scorecard, validating all invariants."""
    new_dict: dict[str, Any] = {
        "id": decision_id,
        "summary": summary,
        "kind": kind,
        "status": status,
        "spans": [span.to_dict() for span in spans],
    }
    if provenance is not None:
        new_dict["provenance"] = provenance
    if waiver_reason is not None:
        new_dict["waiver_reason"] = waiver_reason
    if question is not None:
        new_dict["question"] = question
    if context is not None:
        new_dict["context"] = context

    validated = _parse_record(new_dict, index=0)
    updated_records: list[dict[str, Any]] = []
    replaced = False
    for rec in scorecard.decisions:
        if rec.id == validated.id:
            updated_records.append(validated.to_dict())
            replaced = True
        else:
            updated_records.append(rec.to_dict())
    if not replaced:
        updated_records.append(validated.to_dict())

    return parse_decision_scorecard_data(
        {"version": scorecard.version, "decisions": updated_records}
    )


def serialize_decision_scorecard_json(scorecard: DecisionScorecard) -> str:
    """Serialize a validated decision scorecard to deterministic JSON."""
    payload: dict[str, Any] = {
        "version": scorecard.version,
        "decisions": [rec.to_dict() for rec in scorecard.decisions],
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"
