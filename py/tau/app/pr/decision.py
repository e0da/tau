"""Application action for updating and resolving PR decision scorecard records (#730)."""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from tau.domain.decision_scorecard import (
    DEFAULT_SCORECARD_RELATIVE_PATH,
    DecisionKind,
    DecisionScorecard,
    DecisionScorecardError,
    DecisionStatus,
    detect_scorecard_format,
    empty_decision_scorecard,
    evaluate_decision_scorecard,
    parse_code_span_spec,
    parse_decision_scorecard,
    render_decision_scorecard_json,
    render_decision_scorecard_text,
    resolve_decision_record,
    serialize_decision_scorecard_json,
    upsert_decision_record,
)


def _load_scorecard(target: Path, *, create_if_missing: bool) -> DecisionScorecard:
    fmt = detect_scorecard_format(target.name)
    if fmt != "json":
        raise DecisionScorecardError(
            f"writing decision scorecards requires a .json file, got: {target.name!r}"
        )
    if target.is_symlink():
        raise DecisionScorecardError(f"scorecard path must not be a symlink: {target}")
    if target.exists():
        if not target.is_file():
            raise DecisionScorecardError(f"scorecard path is not a file: {target}")
        return parse_decision_scorecard(target.read_text(encoding="utf-8"), fmt="json")
    if create_if_missing:
        return empty_decision_scorecard()
    raise DecisionScorecardError(f"scorecard file not found: {target}")


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=".decision-scorecard.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
        tmp_path.replace(target)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink()
        raise


def update(  # noqa: PLR0913
    decision_id: str,
    *,
    scorecard_file: Path | None = None,
    status: DecisionStatus = "resolved",
    summary: str | None = None,
    kind: DecisionKind | None = None,
    spans: Sequence[str] | None = None,
    provenance: str | None = None,
    waiver_reason: str | None = None,
    question: str | None = None,
    context: str | None = None,
    create_if_missing: bool = False,
    as_json: bool = False,
) -> int:
    """Resolve or upsert a decision record in a JSON decision scorecard file."""
    target = scorecard_file or Path(DEFAULT_SCORECARD_RELATIVE_PATH)
    try:
        scorecard = _load_scorecard(target, create_if_missing=create_if_missing)
        if any(v is not None for v in (summary, kind, spans, question, context)):
            if summary is None or kind is None or not spans:
                raise DecisionScorecardError(
                    "upserting a decision requires summary, kind, and at least one span"
                )
            updated = upsert_decision_record(
                scorecard,
                decision_id=decision_id,
                summary=summary,
                kind=kind,
                status=status,
                spans=tuple(parse_code_span_spec(spec) for spec in spans),
                provenance=provenance,
                waiver_reason=waiver_reason,
                question=question,
                context=context,
            )
        else:
            updated = resolve_decision_record(
                scorecard,
                decision_id=decision_id,
                status=status,
                provenance=provenance,
                waiver_reason=waiver_reason,
            )
        serialized = serialize_decision_scorecard_json(updated)
        _atomic_write_text(target, serialized)
        report = evaluate_decision_scorecard(updated)
    except (OSError, UnicodeDecodeError, DecisionScorecardError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    output = (
        render_decision_scorecard_json(report)
        if as_json
        else render_decision_scorecard_text(report)
    )
    print(output)
    return 0
