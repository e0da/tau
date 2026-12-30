"""Tests for structured verdict record parser, validator, and Axis 3 delegation (#535, #811)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tau.domain.attack_lenses import (
    ALL_ATTACK_LENSES,
    AttackLensId,
    FalsificationBreak,
    FalsificationEvidence,
    FalsificationHypothesis,
    select_attack_lenses,
)
from tau.domain.verdict_record import (
    VERDICT_RECORD_VERSION,
    Axis12Check,
    ModelEvidenceChecklist,
    VerdictRecord,
    parse_verdict_record,
    pr_body_digest,
    render_verdict_record_block,
    validate_verdict_record,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

# Exact regression payload from https://github.com/e0da/tau/pull/811#pullrequestreview-6541192526
PR_811_HEAD_SHA = "f6a9baccd14437cee048701fd9d23423b9375b0d"
PR_811_ESCAPED_SHORT_COMMENT = (
    "Reviewer: Gemini (independent Cold Red-Team review).\n\n"
    "Verdict: APPROVE. Zero blockers. Verified the shared principal credential settings, "
    "removal of fallbacks, policy regression, and clear CLI errors on denied credentials. "
    "Both reviewed commits have unchanged patches."
)
PR_811_TOUCHED_PATHS: tuple[str, ...] = (
    "py/tau/entrypoints/cli.py",
    "py/tau/adapters/broker_client.py",
    "schemas/system_model.cue",
    "ex/lib/tau/domain/vault.ex",
    "py/tests/test_broker_client.py",
)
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


def _valid_record(  # noqa: PLR0913
    *,
    pr_number: int = 811,
    head_sha: str = PR_811_HEAD_SHA,
    reviewer: str = "e0da-review[bot]",
    pr_body: str = VALID_PR_BODY,
    lenses: tuple[AttackLensId, ...] = ALL_ATTACK_LENSES,
    verdict: str = "APPROVE",
    unresolved_blockers: int = 0,
    axis_1_2_checked: bool = True,
    checklist: ModelEvidenceChecklist | None = None,
    breaks: tuple[FalsificationBreak, ...] = (),
) -> str:
    hypotheses = tuple(
        FalsificationHypothesis(
            lens_id=lid,
            hypothesis=f"Attempted to break invariant under {lid}",
            why_resisted=f"Verified fail-closed guard and negative control for {lid}",
        )
        for lid in lenses
    )
    record = VerdictRecord(
        schema_version=VERDICT_RECORD_VERSION,
        pr_number=pr_number,
        head_sha=head_sha,
        reviewer=reviewer,
        reviewer_harness="gemini",
        verdict=verdict,  # type: ignore[arg-type]
        pr_body_sha256=pr_body_digest(pr_body),
        axis_1_2=Axis12Check(
            checked=axis_1_2_checked,
            summary="Verified domain laws, CLI wiring, and model alignment.",
        ),
        model_evidence_checklist=checklist or ModelEvidenceChecklist(True, True, True),
        axis_3_falsification=FalsificationEvidence(
            verdict="fail" if breaks else "pass",
            hypotheses=hypotheses,
            breaks=breaks,
        ),
        unresolved_blockers=unresolved_blockers,
    )
    return f"Cold Red-Team Review\n\n{render_verdict_record_block(record)}"


def test_pr_811_escaped_short_comment_rejected_by_domain_parser_and_validator() -> None:
    """Domain parser and validator reject #811 short prose deterministically."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    record, parse_errors = parse_verdict_record(PR_811_ESCAPED_SHORT_COMMENT)
    assert record is None
    assert any("missing structured verdict record block" in e for e in parse_errors)

    errs = validate_verdict_record(
        PR_811_ESCAPED_SHORT_COMMENT,
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        expected_reviewer="e0da-review[bot]",
        pr_body=VALID_PR_BODY,
        required_lenses=selection.lens_ids,
        requires_red_team=selection.requires_red_team,
    )
    assert any("missing structured verdict record block" in e for e in errs)


def test_valid_verdict_record_round_trips_and_accepts_same_change_heads() -> None:
    """Positive control: valid record parses, passes validation, and honors same_change_heads."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    assert selection.tier == "tier_2"
    assert selection.requires_red_team is True

    valid_body = _valid_record(lenses=selection.lens_ids)
    parsed, parse_errs = parse_verdict_record(valid_body)
    assert parse_errs == () and parsed is not None
    assert parsed.head_sha == PR_811_HEAD_SHA

    assert (
        validate_verdict_record(
            valid_body,
            pr_number=811,
            head_sha=PR_811_HEAD_SHA,
            pr_author="e0da-tau[bot]",
            expected_reviewer="e0da-review[bot]",
            pr_body=VALID_PR_BODY,
            required_lenses=selection.lens_ids,
            requires_red_team=selection.requires_red_team,
        )
        == ()
    )

    restacked_head = "9" * 40
    assert (
        validate_verdict_record(
            valid_body,
            pr_number=811,
            head_sha=restacked_head,
            pr_author="e0da-tau[bot]",
            expected_reviewer="e0da-review[bot]",
            pr_body=VALID_PR_BODY,
            required_lenses=selection.lens_ids,
            requires_red_team=selection.requires_red_team,
            same_change_heads=frozenset({PR_811_HEAD_SHA}),
        )
        == ()
    )


def test_negative_controls_for_verdict_record_binding_staleness_actor_and_axis3_lenses() -> None:
    """Deterministic rejection of every invalid verdict record condition."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    required = selection.lens_ids
    assert len(required) >= 2

    # 1. Missing even one required Axis 3 lens fails via existing validate_falsification_evidence
    missing_one = _valid_record(lenses=required[:-1])
    errs_lens = validate_verdict_record(
        missing_one,
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        expected_reviewer="e0da-review[bot]",
        pr_body=VALID_PR_BODY,
        required_lenses=required,
        requires_red_team=True,
    )
    assert any("missing falsification hypotheses for required lenses" in e for e in errs_lens)

    # 2. Authored-self verdict record rejected
    self_record = _valid_record(reviewer="e0da-tau[bot]", lenses=required)
    errs_self = validate_verdict_record(
        self_record,
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        pr_body=VALID_PR_BODY,
        required_lenses=required,
        requires_red_team=True,
    )
    assert any("authored-self verdict record rejected" in e for e in errs_self)

    # 3. Wrong reviewer actor rejected
    errs_actor = validate_verdict_record(
        _valid_record(reviewer="rogue-reviewer[bot]", lenses=required),
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        expected_reviewer="e0da-review[bot]",
        pr_body=VALID_PR_BODY,
        required_lenses=required,
        requires_red_team=True,
    )
    assert any("wrong reviewer identity" in e for e in errs_actor)

    # 4. Stale head SHA rejected
    errs_head = validate_verdict_record(
        _valid_record(head_sha="1" * 40, lenses=required),
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        pr_body=VALID_PR_BODY,
        required_lenses=required,
        requires_red_team=True,
    )
    assert any("stale verdict record: head_sha" in e for e in errs_head)

    # 5. Changed substantive PR body/evidence invalidates stale verdict record
    errs_body = validate_verdict_record(
        _valid_record(pr_body=VALID_PR_BODY, lenses=required),
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        pr_body=VALID_PR_BODY + "\nChanged claim after review.\n",
        required_lenses=required,
        requires_red_team=True,
    )
    assert any("PR body/evidence changed since review" in e for e in errs_body)

    # 6. Unresolved blockers, unchecked Axis 1/2, incomplete checklist, or COMMENT verdict
    for label, body in (
        ("blockers", _valid_record(unresolved_blockers=1, lenses=required)),
        ("axis12", _valid_record(axis_1_2_checked=False, lenses=required)),
        (
            "checklist",
            _valid_record(
                checklist=ModelEvidenceChecklist(True, True, False),
                lenses=required,
            ),
        ),
        ("comment_verdict", _valid_record(verdict="COMMENT", lenses=required)),
        (
            "unresolved_break",
            _valid_record(
                lenses=required,
                breaks=(
                    FalsificationBreak(
                        lens_id=required[0],
                        location="py/tau/app/pr/review.py:100",
                        counterexample="short comment",
                        violated_invariant="verdict record required",
                    ),
                ),
            ),
        ),
    ):
        errs = validate_verdict_record(
            body,
            pr_number=811,
            head_sha=PR_811_HEAD_SHA,
            pr_author="e0da-tau[bot]",
            pr_body=VALID_PR_BODY,
            required_lenses=required,
            requires_red_team=True,
        )
        assert errs, f"expected deterministic rejection for {label}"


def test_verdict_record_cue_schema_validates_positive_and_rejects_broken_approve(
    tmp_path: Path,
) -> None:
    """CUE schema `schemas/verdict_record.cue` enforces `#PrVerdictRecord` invariants."""
    record, errs = parse_verdict_record(_valid_record())
    assert errs == () and record is not None
    raw_block = render_verdict_record_block(record).splitlines()[1:-1]
    payload = json.loads("\n".join(raw_block))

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

    bad_payload = dict(payload, unresolved_blockers=1)
    bad_file = tmp_path / "bad.json"
    bad_file.write_text(json.dumps(bad_payload), encoding="utf-8")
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
    assert bad.returncode != 0
