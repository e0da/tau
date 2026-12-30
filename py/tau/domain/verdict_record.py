"""Canonical, versioned PR verdict record types, digest, and renderer (#535, #668, #772)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

from tau.domain.attack_lenses import FalsificationEvidence

VERDICT_RECORD_VERSION = "tau.verdict_record.v1"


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
