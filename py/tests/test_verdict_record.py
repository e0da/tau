"""Tests for structured verdict record schema, digest, and renderer (#535, #668, #772)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tau.domain.attack_lenses import (
    FalsificationEvidence,
    FalsificationHypothesis,
)
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    pr_body_digest,
    render_verdict_record_block,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PR_811_HEAD_SHA = "f6a9baccd14437cee048701fd9d23423b9375b0d"
VALID_PR_BODY = (
    "As an **operator**, I can **require explicit principal credentials**, "
    "so that **ambient credential fallbacks fail closed**.\n\n"
    "## Summary\nEnforce explicit principal credentials.\n\n"
    "## Verification\n"
    "- **Which repo?** This change names nothing private; overlay parts go to an overlay.\n"
    "- **Observed failure (Red) / Legacy pin:** `pytest py/tests/test_broker_client.py` failed.\n"
    "- **Passing checks (Green):** `mise run check` passed.\n\n"
    "## Defenses\n- `py/tau/adapters/broker_client.py:1`: fail closed without broker token.\n\n"
    "## Principles Cited\n- **No Band-Aids:** explicit principal credential contract.\n"
)


def _sample_record() -> VerdictRecord:
    return VerdictRecord(
        schema_version=VERDICT_RECORD_VERSION,
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        reviewer="e0da-review[bot]",
        reviewer_harness="cold-review",
        verdict="APPROVE",
        pr_body_sha256=pr_body_digest(VALID_PR_BODY),
        axis_1_2=Axis12Check(
            checked=True,
            summary="Verified diff, model bindings, and negative controls.",
        ),
        model_evidence_checklist=ModelEvidenceChecklist(
            model_checked=True,
            tests_verified=True,
            negative_controls_verified=True,
        ),
        axis_3_falsification=FalsificationEvidence(
            verdict="pass",
            hypotheses=(
                FalsificationHypothesis(
                    lens_id="security_trust_boundary",
                    hypothesis="Attempted unauthenticated fallback to ambient credentials.",
                    why_resisted="Broker client fails closed when bearer token is absent.",
                ),
            ),
            breaks=(),
        ),
        unresolved_blockers=0,
    )


def test_pr_body_digest_normalizes_whitespace_and_detects_substantive_edits() -> None:
    base = pr_body_digest("Line 1\nLine 2\n")
    assert base == pr_body_digest("  Line 1  \r\nLine 2   \r\n\n")
    assert len(base) == 64
    assert base != pr_body_digest("Line 1\nLine 2 changed\n")


def test_render_verdict_record_block_emits_canonical_fenced_json() -> None:
    rendered = render_verdict_record_block(_sample_record())
    lines = rendered.splitlines()
    assert lines[0] == "```tau-verdict-record"
    assert lines[-1] == "```"
    payload = json.loads("\n".join(lines[1:-1]))
    assert payload["schema_version"] == VERDICT_RECORD_VERSION
    assert payload["pr_number"] == 811
    assert payload["head_sha"] == PR_811_HEAD_SHA
    assert payload["verdict"] == "APPROVE"
    assert payload["unresolved_blockers"] == 0


def test_verdict_record_cue_schema_validates_positive_and_rejects_broken_approve(
    tmp_path: Path,
) -> None:
    """CUE schema `schemas/verdict_record.cue` enforces `#PrVerdictRecord` invariants."""
    rendered = render_verdict_record_block(_sample_record())
    payload = json.loads("\n".join(rendered.splitlines()[1:-1]))

    good_file = tmp_path / "good.json"
    good_file.write_text(json.dumps(payload), encoding="utf-8")
    good = subprocess.run(
        [
            "cue",
            "vet",
            "-d",
            "#PrVerdictRecord",
            str(REPO_ROOT / "schemas" / "verdict_record.cue"),
            str(good_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert good.returncode == 0, good.stderr

    for bad_name, mutated in (
        ("unresolved_blockers", dict(payload, unresolved_blockers=1)),
        ("short_head_sha", dict(payload, head_sha="abc1234")),
        ("unchecked_axis12", dict(payload, axis_1_2={"checked": False, "summary": "skipped"})),
        (
            "failed_axis3",
            dict(
                payload,
                axis_3_falsification={"verdict": "fail", "hypotheses": [], "breaks": []},
            ),
        ),
        (
            "pass_with_breaks",
            dict(
                payload,
                axis_3_falsification={
                    "verdict": "pass",
                    "hypotheses": payload["axis_3_falsification"]["hypotheses"],
                    "breaks": [
                        {
                            "lens_id": "security_trust_boundary",
                            "location": "py/tau/app/pr/review.py:1",
                            "counterexample": "bypass",
                            "violated_invariant": "verdict record required",
                        }
                    ],
                },
            ),
        ),
        (
            "fail_without_breaks",
            dict(
                payload,
                verdict="REQUEST_CHANGES",
                axis_3_falsification={"verdict": "fail", "hypotheses": [], "breaks": []},
            ),
        ),
        ("whitespace_reviewer", dict(payload, reviewer="   \t\n")),
        ("whitespace_harness", dict(payload, reviewer_harness="   ")),
        ("whitespace_summary", dict(payload, axis_1_2={"checked": True, "summary": " \n "})),
        (
            "whitespace_hypothesis",
            dict(
                payload,
                axis_3_falsification={
                    "verdict": "pass",
                    "hypotheses": [
                        {
                            "lens_id": "security_trust_boundary",
                            "hypothesis": "   ",
                            "why_resisted": "ok",
                        }
                    ],
                    "breaks": [],
                },
            ),
        ),
        (
            "whitespace_break",
            dict(
                payload,
                verdict="REQUEST_CHANGES",
                axis_3_falsification={
                    "verdict": "fail",
                    "hypotheses": [],
                    "breaks": [
                        {
                            "lens_id": "security_trust_boundary",
                            "location": "   ",
                            "counterexample": "x",
                            "violated_invariant": "y",
                        }
                    ],
                },
            ),
        ),
    ):
        bad_file = tmp_path / f"{bad_name}.json"
        bad_file.write_text(json.dumps(mutated), encoding="utf-8")
        bad = subprocess.run(
            [
                "cue",
                "vet",
                "-d",
                "#PrVerdictRecord",
                str(REPO_ROOT / "schemas" / "verdict_record.cue"),
                str(bad_file),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert bad.returncode != 0, f"expected CUE schema rejection for {bad_name}"
