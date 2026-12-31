"""Canonical, versioned PR verdict record parser and validator (#535, #668, #772).

Enforces a single head-bound, identity-bound verdict record contract on BOTH:
1. Write side: before posting a successful `tau / review` check run or `APPROVE` verdict.
2. Read/gate side: before Ready/merge transitions and Model 0026 review-quorum promotion.

Axis 3 falsification validation delegates directly to
``tau.domain.attack_lenses.validate_falsification_evidence`` (no second Axis 3 validator).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

from tau.domain.attack_lenses import (
    ALL_ATTACK_LENSES,
    AttackLensId,
    FalsificationBreak,
    FalsificationEvidence,
    FalsificationHypothesis,
    validate_falsification_evidence,
)

VERDICT_RECORD_VERSION = "tau.verdict_record.v1"
_VALID_VERDICTS = frozenset({"APPROVE", "REQUEST_CHANGES", "COMMENT"})
_VALID_LENS_SET: frozenset[str] = frozenset(ALL_ATTACK_LENSES)
_HEX_40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_HEX_64_RE = re.compile(r"^[0-9a-f]{64}$")
_FENCED_JSON_RE = re.compile(
    r"```(tau-verdict-record|json)\s*\n(.*?)\n```",
    re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class Axis12Check:
    """Axis 1/2 correctness, architecture, and specification review summary."""

    checked: bool
    summary: str


@dataclass(frozen=True, slots=True)
class ModelEvidenceChecklist:
    """Required model-to-ship and empirical evidence verification flags."""

    model_checked: bool
    tests_verified: bool
    negative_controls_verified: bool


@dataclass(frozen=True, slots=True)
class VerdictRecord:
    """Canonical structured verdict record bound to PR, exact head SHA, and reviewer."""

    schema_version: str
    pr_number: int
    head_sha: str
    reviewer: str
    reviewer_harness: str
    verdict: Literal["APPROVE", "REQUEST_CHANGES", "COMMENT"]
    pr_body_sha256: str
    axis_1_2: Axis12Check
    model_evidence_checklist: ModelEvidenceChecklist
    axis_3_falsification: FalsificationEvidence
    unresolved_blockers: int


def pr_body_digest(body: str) -> str:
    """Return a deterministic SHA-256 hex digest of normalized substantive PR body text."""
    normalized = "\n".join(
        line.rstrip() for line in body.replace("\r\n", "\n").strip().splitlines()
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def render_verdict_record_block(record: VerdictRecord) -> str:
    """Serialize a `VerdictRecord` as a canonical fenced `tau-verdict-record` JSON block."""
    payload: dict[str, Any] = {
        "schema_version": record.schema_version,
        "pr_number": record.pr_number,
        "head_sha": record.head_sha,
        "reviewer": record.reviewer,
        "reviewer_harness": record.reviewer_harness,
        "verdict": record.verdict,
        "pr_body_sha256": record.pr_body_sha256,
        "axis_1_2": {
            "checked": record.axis_1_2.checked,
            "summary": record.axis_1_2.summary,
        },
        "model_evidence_checklist": {
            "model_checked": record.model_evidence_checklist.model_checked,
            "tests_verified": record.model_evidence_checklist.tests_verified,
            "negative_controls_verified": (
                record.model_evidence_checklist.negative_controls_verified
            ),
        },
        "axis_3_falsification": {
            "verdict": record.axis_3_falsification.verdict,
            "hypotheses": [
                {
                    "lens_id": hyp.lens_id,
                    "hypothesis": hyp.hypothesis,
                    "why_resisted": hyp.why_resisted,
                }
                for hyp in record.axis_3_falsification.hypotheses
            ],
            "breaks": [
                {
                    "lens_id": brk.lens_id,
                    "location": brk.location,
                    "counterexample": brk.counterexample,
                    "violated_invariant": brk.violated_invariant,
                }
                for brk in record.axis_3_falsification.breaks
            ],
        },
        "unresolved_blockers": record.unresolved_blockers,
    }
    return f"```tau-verdict-record\n{json.dumps(payload, indent=2, sort_keys=True)}\n```"


def _parse_json_object(text: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"malformed verdict record JSON: {exc.msg}"
    if isinstance(loaded, dict):
        return cast(dict[str, Any], loaded), None
    return None, "verdict record JSON must be an object"


def _extract_fenced_record_dict(body: str) -> tuple[dict[str, Any] | None, str | None]:
    candidates: list[dict[str, Any]] = []
    for match in _FENCED_JSON_RE.finditer(body):
        tag = match.group(1)
        loaded, err = _parse_json_object(match.group(2).strip())
        if tag == "tau-verdict-record":
            if err is not None or loaded is None:
                return None, err or "malformed tau-verdict-record block"
            candidates.append(loaded)
        elif err is None and loaded is not None and "schema_version" in loaded:
            candidates.append(loaded)
    if len(candidates) > 1:
        return (
            None,
            f"ambiguous verdict record: found {len(candidates)} candidate blocks; "
            "expected exactly 1",
        )
    if len(candidates) == 1:
        return candidates[0], None
    return None, f"missing structured verdict record block (`{VERDICT_RECORD_VERSION}`)"


def _extract_raw_record_dict(body: str) -> tuple[dict[str, Any] | None, str | None]:
    stripped = body.strip()
    if not stripped:
        return None, "missing structured verdict record (empty review body)"
    if stripped.startswith("{"):
        return _parse_json_object(stripped)
    return _extract_fenced_record_dict(body)


def _non_empty_str(raw: Mapping[str, Any], field: str, errors: list[str]) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"verdict record field {field!r} must be a non-empty string")
        return ""
    return value.strip()


def _strict_bool(raw: Mapping[str, Any], field: str, prefix: str, errors: list[str]) -> bool:
    value = raw.get(field)
    if not isinstance(value, bool):
        errors.append(f"verdict record field '{prefix}.{field}' must be a boolean")
        return False
    return value


def _parse_int_field(raw: Mapping[str, Any], field: str, minimum: int, errors: list[str]) -> int:
    value = raw.get(field)
    if isinstance(value, int) and not isinstance(value, bool) and value >= minimum:
        return value
    errors.append(f"verdict record field {field!r} must be an integer >= {minimum}")
    return minimum - 1


def _strict_nested_str(
    raw: Mapping[str, Any],
    field: str,
    prefix: str,
    errors: list[str],
) -> str:
    value = raw.get(field)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{prefix}.{field} must be a non-empty string")
        return ""
    return value.strip()


def _parse_hypotheses(
    raw_items: object,
    errors: list[str],
) -> tuple[FalsificationHypothesis, ...]:
    if not isinstance(raw_items, list):
        errors.append("verdict record 'axis_3_falsification.hypotheses' must be a list")
        return ()
    result: list[FalsificationHypothesis] = []
    for idx, item in enumerate(cast(list[object], raw_items)):
        prefix = f"axis_3_falsification.hypotheses[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} must be an object")
            continue
        rec = cast(dict[str, Any], item)
        lens_id = _strict_nested_str(rec, "lens_id", prefix, errors)
        if lens_id and lens_id not in _VALID_LENS_SET:
            errors.append(f"{prefix} unknown lens_id {lens_id!r}")
            continue
        hypothesis = _strict_nested_str(rec, "hypothesis", prefix, errors)
        why_resisted = _strict_nested_str(rec, "why_resisted", prefix, errors)
        if lens_id and hypothesis and why_resisted:
            result.append(
                FalsificationHypothesis(
                    lens_id=cast(AttackLensId, lens_id),
                    hypothesis=hypothesis,
                    why_resisted=why_resisted,
                )
            )
    return tuple(result)


def _parse_breaks(
    raw_items: object,
    errors: list[str],
) -> tuple[FalsificationBreak, ...]:
    if not isinstance(raw_items, list):
        errors.append("verdict record 'axis_3_falsification.breaks' must be a list")
        return ()
    result: list[FalsificationBreak] = []
    for idx, item in enumerate(cast(list[object], raw_items)):
        prefix = f"axis_3_falsification.breaks[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} must be an object")
            continue
        rec = cast(dict[str, Any], item)
        lens_id = _strict_nested_str(rec, "lens_id", prefix, errors)
        if lens_id and lens_id not in _VALID_LENS_SET:
            errors.append(f"{prefix} unknown lens_id {lens_id!r}")
            continue
        location = _strict_nested_str(rec, "location", prefix, errors)
        counterexample = _strict_nested_str(rec, "counterexample", prefix, errors)
        violated_invariant = _strict_nested_str(rec, "violated_invariant", prefix, errors)
        if lens_id and location and counterexample and violated_invariant:
            result.append(
                FalsificationBreak(
                    lens_id=cast(AttackLensId, lens_id),
                    location=location,
                    counterexample=counterexample,
                    violated_invariant=violated_invariant,
                )
            )
    return tuple(result)


def _parse_axis12(raw: Mapping[str, Any], errors: list[str]) -> Axis12Check:
    axis12_raw = raw.get("axis_1_2")
    if not isinstance(axis12_raw, dict):
        errors.append("verdict record field 'axis_1_2' must be an object")
        return Axis12Check(checked=False, summary="")
    axis12_dict = cast(dict[str, Any], axis12_raw)
    return Axis12Check(
        checked=_strict_bool(axis12_dict, "checked", "axis_1_2", errors),
        summary=_non_empty_str(axis12_dict, "summary", errors),
    )


def _parse_checklist(raw: Mapping[str, Any], errors: list[str]) -> ModelEvidenceChecklist:
    checklist_raw = raw.get("model_evidence_checklist")
    if not isinstance(checklist_raw, dict):
        errors.append("verdict record field 'model_evidence_checklist' must be an object")
        return ModelEvidenceChecklist(False, False, False)
    cl_dict = cast(dict[str, Any], checklist_raw)
    return ModelEvidenceChecklist(
        model_checked=_strict_bool(cl_dict, "model_checked", "model_evidence_checklist", errors),
        tests_verified=_strict_bool(cl_dict, "tests_verified", "model_evidence_checklist", errors),
        negative_controls_verified=_strict_bool(
            cl_dict, "negative_controls_verified", "model_evidence_checklist", errors
        ),
    )


def _parse_axis_3(raw: Mapping[str, Any], errors: list[str]) -> FalsificationEvidence:
    section = raw.get("axis_3_falsification")
    if not isinstance(section, dict):
        errors.append("verdict record field 'axis_3_falsification' must be an object")
        return FalsificationEvidence(verdict="fail")
    rec = cast(dict[str, Any], section)
    verdict_raw = str(rec.get("verdict") or "").strip()
    if verdict_raw == "pass":
        verdict: Literal["pass", "fail"] = "pass"
    elif verdict_raw == "fail":
        verdict = "fail"
    else:
        errors.append(
            f"verdict record 'axis_3_falsification.verdict' must be 'pass' or 'fail' "
            f"(got {verdict_raw!r})"
        )
        verdict = "fail"
    if "hypotheses" not in rec:
        errors.append("verdict record 'axis_3_falsification.hypotheses' is required")
        hypotheses: tuple[FalsificationHypothesis, ...] = ()
    else:
        hypotheses = _parse_hypotheses(rec["hypotheses"], errors)
    if "breaks" not in rec:
        errors.append("verdict record 'axis_3_falsification.breaks' is required")
        breaks: tuple[FalsificationBreak, ...] = ()
    else:
        breaks = _parse_breaks(rec["breaks"], errors)
    return FalsificationEvidence(verdict=verdict, hypotheses=hypotheses, breaks=breaks)


def _parse_verdict(
    raw: Mapping[str, Any],
    errors: list[str],
) -> Literal["APPROVE", "REQUEST_CHANGES", "COMMENT"]:
    verdict_str = _non_empty_str(raw, "verdict", errors)
    if verdict_str and verdict_str not in _VALID_VERDICTS:
        errors.append(f"verdict record 'verdict' must be one of {sorted(_VALID_VERDICTS)}")
    return cast(
        Literal["APPROVE", "REQUEST_CHANGES", "COMMENT"],
        verdict_str if verdict_str in _VALID_VERDICTS else "COMMENT",
    )


def parse_verdict_record(body: str) -> tuple[VerdictRecord | None, tuple[str, ...]]:
    """Parse a structured `tau.verdict_record.v1` block from a review/check summary body."""
    raw, extract_err = _extract_raw_record_dict(body)
    if extract_err is not None or raw is None:
        return None, (extract_err or "missing structured verdict record",)

    errors: list[str] = []
    schema_version = _non_empty_str(raw, "schema_version", errors)
    if schema_version and schema_version != VERDICT_RECORD_VERSION:
        errors.append(
            f"unsupported verdict record schema_version {schema_version!r} "
            f"(expected {VERDICT_RECORD_VERSION!r})"
        )

    pr_number = _parse_int_field(raw, "pr_number", 1, errors)
    head_sha = _non_empty_str(raw, "head_sha", errors)
    if head_sha and not _HEX_40_RE.match(head_sha):
        errors.append(f"verdict record 'head_sha' must be a 40-hex commit SHA (got {head_sha!r})")

    reviewer = _non_empty_str(raw, "reviewer", errors)
    reviewer_harness = _non_empty_str(raw, "reviewer_harness", errors)
    verdict = _parse_verdict(raw, errors)
    body_sha = _non_empty_str(raw, "pr_body_sha256", errors)
    if body_sha and not _HEX_64_RE.match(body_sha):
        errors.append("verdict record 'pr_body_sha256' must be a 64-hex lowercase SHA-256 digest")

    axis_1_2 = _parse_axis12(raw, errors)
    checklist = _parse_checklist(raw, errors)
    axis_3 = _parse_axis_3(raw, errors)
    unresolved_blockers = _parse_int_field(raw, "unresolved_blockers", 0, errors)

    if errors:
        return None, tuple(errors)
    return (
        VerdictRecord(
            schema_version=schema_version,
            pr_number=pr_number,
            head_sha=head_sha.lower(),
            reviewer=reviewer,
            reviewer_harness=reviewer_harness,
            verdict=verdict,
            pr_body_sha256=body_sha,
            axis_1_2=axis_1_2,
            model_evidence_checklist=checklist,
            axis_3_falsification=axis_3,
            unresolved_blockers=unresolved_blockers,
        ),
        (),
    )


def _validate_approve_invariants(record: VerdictRecord) -> list[str]:
    errors: list[str] = []
    if record.unresolved_blockers != 0:
        errors.append(f"verdict record has {record.unresolved_blockers} unresolved blocker(s)")
    if not record.axis_1_2.checked:
        errors.append("verdict record axis_1_2.checked must be true for APPROVE")
    cl = record.model_evidence_checklist
    if not (cl.model_checked and cl.tests_verified and cl.negative_controls_verified):
        errors.append(
            "verdict record model_evidence_checklist requires model_checked, "
            "tests_verified, and negative_controls_verified to all be true"
        )
    if record.axis_3_falsification.verdict != "pass":
        errors.append("verdict record axis_3_falsification.verdict must be 'pass' for APPROVE")
    return errors


def _validate_unconditional_invariants(record: VerdictRecord) -> list[str]:
    errors: list[str] = []
    if record.axis_3_falsification.verdict == "pass":
        if record.axis_3_falsification.breaks:
            errors.append(
                "verdict record axis_3_falsification.breaks must be empty when "
                "axis_3_falsification.verdict is 'pass' "
                f"(found {len(record.axis_3_falsification.breaks)} break(s))"
            )
    else:
        errors.extend(validate_falsification_evidence(record.axis_3_falsification))
    if record.verdict == "APPROVE":
        errors.extend(_validate_approve_invariants(record))
    return errors


def _validate_freshness(
    record: VerdictRecord,
    *,
    pr_number: int,
    head_sha: str,
    pr_body: str | None,
    same_change_heads: frozenset[str] = frozenset(),
) -> list[str]:
    errors: list[str] = []
    if record.pr_number != pr_number:
        errors.append(f"verdict record pr_number={record.pr_number} does not match PR #{pr_number}")
    accepted_heads = {head_sha.strip().lower()} | {
        sha.strip().lower() for sha in same_change_heads if sha.strip()
    }
    if record.head_sha.lower() not in accepted_heads:
        errors.append(
            f"stale verdict record: head_sha={record.head_sha!r} does not match "
            f"current head {head_sha.strip()!r}"
        )
    if pr_body is not None:
        current_digest = pr_body_digest(pr_body)
        if record.pr_body_sha256 != current_digest:
            errors.append(
                "stale verdict record: PR body/evidence changed since review "
                f"(record={record.pr_body_sha256[:12]}, current={current_digest[:12]})"
            )
    return errors


def _validate_reviewer_identity(
    record: VerdictRecord,
    *,
    pr_author: str | None,
    expected_reviewer: str | None,
) -> list[str]:
    errors: list[str] = []
    if pr_author and record.reviewer.strip().lower() == pr_author.strip().lower():
        errors.append(
            f"authored-self verdict record rejected: reviewer {record.reviewer!r} "
            f"matches PR author {pr_author!r}"
        )
    if expected_reviewer and record.reviewer.strip().lower() != expected_reviewer.strip().lower():
        errors.append(
            f"wrong reviewer identity: verdict record reviewer {record.reviewer!r} "
            f"does not match expected reviewer {expected_reviewer!r}"
        )
    return errors


_REVIEWER_HEADER_RE = re.compile(r"^Reviewer:\s*(.+?)\s*$", re.IGNORECASE)


def reviewer_header_error(body: str, *, expected_model: str, pr_number: int) -> str | None:
    """Require visible reviewer attribution to match the structured verdict."""
    lines = body.lstrip("\ufeff").splitlines()
    first_line = lines[0].strip() if lines else ""
    match = _REVIEWER_HEADER_RE.fullmatch(first_line)
    if match is None:
        return (
            f"PR #{pr_number}: review body must open with 'Reviewer: <model>' on line 1 "
            f"matching verdict record reviewer {expected_model!r}"
        )
    header_val = match.group(1).strip()
    if header_val.lower() == "carried":
        return f"PR #{pr_number}: carried reviewer attribution ('Reviewer: carried') is not allowed"
    if header_val.lower() != expected_model.strip().lower():
        return (
            f"PR #{pr_number}: 'Reviewer:' header {header_val!r} does not match "
            f"verdict record reviewer {expected_model!r}"
        )
    return None


def validate_verdict_record(  # noqa: PLR0913
    body: str,
    *,
    pr_number: int,
    head_sha: str,
    pr_author: str | None = None,
    expected_reviewer: str | None = None,
    pr_body: str | None = None,
    required_lenses: Sequence[AttackLensId] = (),
    requires_red_team: bool = False,
    require_approve: bool = True,
    require_reviewer_header: bool = False,
    same_change_heads: frozenset[str] = frozenset(),
) -> tuple[str, ...]:
    """Validate a PR review/check body against the canonical verdict record & Axis 3 (#535)."""
    record, parse_errors = parse_verdict_record(body)
    if parse_errors or record is None:
        return parse_errors

    errors = _validate_freshness(
        record,
        pr_number=pr_number,
        head_sha=head_sha,
        pr_body=pr_body,
        same_change_heads=same_change_heads,
    )
    errors.extend(
        _validate_reviewer_identity(
            record,
            pr_author=pr_author,
            expected_reviewer=expected_reviewer,
        )
    )
    if require_reviewer_header:
        header_error = reviewer_header_error(
            body, expected_model=record.reviewer, pr_number=pr_number
        )
        if header_error is not None:
            errors.append(header_error)
    errors.extend(_validate_unconditional_invariants(record))
    if require_approve and record.verdict != "APPROVE":
        errors.append(f"verdict record verdict {record.verdict!r} cannot satisfy APPROVE gate")
    if record.axis_3_falsification.verdict == "pass" and (requires_red_team or required_lenses):
        min_hyp = max(2, len(set(required_lenses))) if requires_red_team else 1
        errors.extend(
            validate_falsification_evidence(
                record.axis_3_falsification,
                min_hypotheses=min_hyp,
                required_lenses=required_lenses,
            )
        )
    return tuple(errors)
