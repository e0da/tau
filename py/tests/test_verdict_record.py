"""Tests for structured verdict record schema, parser, and Axis 3 validator (#535, #811)."""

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
    axis_3_verdict: str | None = None,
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
            verdict=(axis_3_verdict or ("fail" if breaks else "pass")),  # type: ignore[arg-type]
            hypotheses=hypotheses,
            breaks=breaks,
        ),
        unresolved_blockers=unresolved_blockers,
    )
    return f"Cold Red-Team Review\n\n{render_verdict_record_block(record)}"


def test_pr_body_digest_normalizes_whitespace_and_detects_substantive_edits() -> None:
    base = pr_body_digest("Line 1\nLine 2\n")
    assert base == pr_body_digest("  Line 1  \r\nLine 2   \r\n\n")
    assert len(base) == 64
    assert base != pr_body_digest("Line 1\nLine 2 changed\n")


def test_render_verdict_record_block_emits_canonical_fenced_json() -> None:
    record, errs = parse_verdict_record(_valid_record())
    assert errs == () and record is not None
    rendered = render_verdict_record_block(record)
    lines = rendered.splitlines()
    assert lines[0] == "```tau-verdict-record"
    assert lines[-1] == "```"
    payload = json.loads("\n".join(lines[1:-1]))
    assert payload["schema_version"] == VERDICT_RECORD_VERSION
    assert payload["pr_number"] == 811
    assert payload["head_sha"] == PR_811_HEAD_SHA
    assert payload["verdict"] == "APPROVE"
    assert payload["unresolved_blockers"] == 0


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


def test_parser_and_validator_hardening_against_malformed_ambiguous_and_tier0_breaks() -> None:
    """Regressions for #832 Pass 1 blockers: tier-0 breaks, non-string fields, fence ambiguity."""
    # 1. Non-empty breaks with verdict=='pass' MUST fail APPROVE even when requires_red_team=False
    tier0_with_break = _valid_record(
        lenses=(),
        axis_3_verdict="pass",
        breaks=(
            FalsificationBreak(
                lens_id="hostile_input",
                location="py/tau/domain/verdict_record.py:1",
                counterexample="unhandled break",
                violated_invariant="no breaks on APPROVE",
            ),
        ),
    )
    errs_tier0 = validate_verdict_record(
        tier0_with_break,
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        pr_body=VALID_PR_BODY,
        required_lenses=(),
        requires_red_team=False,
    )
    assert any("axis_3_falsification.breaks must be empty" in e for e in errs_tier0)

    # 2. Strict string types in hypotheses and breaks (reject bool/int/list/dict/whitespace)
    parsed, errs = parse_verdict_record(_valid_record(lenses=("hostile_input",)))
    assert errs == () and parsed is not None
    base_payload = json.loads("\n".join(render_verdict_record_block(parsed).splitlines()[1:-1]))
    for bad_val in (True, 123, ["x"], {"k": "v"}, "   "):
        mutated_hyp = json.loads(json.dumps(base_payload))
        mutated_hyp["axis_3_falsification"]["hypotheses"][0]["hypothesis"] = bad_val
        rec, p_errs = parse_verdict_record(json.dumps(mutated_hyp))
        assert rec is None and any("must be a non-empty string" in e for e in p_errs), bad_val

        mutated_brk = json.loads(json.dumps(base_payload))
        mutated_brk["axis_3_falsification"]["breaks"] = [
            {
                "lens_id": "hostile_input",
                "location": bad_val,
                "counterexample": "x",
                "violated_invariant": "y",
            }
        ]
        rec_b, b_errs = parse_verdict_record(json.dumps(mutated_brk))
        assert rec_b is None and any("must be a non-empty string" in e for e in b_errs), bad_val

    # 3. Malformed tau-verdict-record block fails closed (never falls through to later json)
    valid_json_block = render_verdict_record_block(parsed).replace(
        "```tau-verdict-record", "```json"
    )
    malformed_then_valid = f"```tau-verdict-record\n{{bad json\n```\n\n{valid_json_block}"
    rec_mal, mal_errs = parse_verdict_record(malformed_then_valid)
    assert rec_mal is None and any("malformed verdict record JSON" in e for e in mal_errs)

    # 4. Multiple candidate verdict record blocks fail closed with ambiguity error
    two_blocks = f"{render_verdict_record_block(parsed)}\n\n{valid_json_block}"
    rec_dup, dup_errs = parse_verdict_record(two_blocks)
    assert rec_dup is None and any("ambiguous verdict record" in e for e in dup_errs)


def test_negative_controls_for_verdict_record_binding_staleness_actor_and_axis3_lenses() -> None:
    """Deterministic rejection of every invalid verdict record condition."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    required = selection.lens_ids
    assert len(required) >= 2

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

    errs_self = validate_verdict_record(
        _valid_record(reviewer="e0da-tau[bot]", lenses=required),
        pr_number=811,
        head_sha=PR_811_HEAD_SHA,
        pr_author="e0da-tau[bot]",
        pr_body=VALID_PR_BODY,
        required_lenses=required,
        requires_red_team=True,
    )
    assert any("authored-self verdict record rejected" in e for e in errs_self)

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


def test_unconditional_invariants_and_strict_axis3_keys_when_require_approve_false() -> None:
    """Schema invariants and strict axis_3 keys apply regardless of require_approve (#832)."""
    valid_break = FalsificationBreak(
        lens_id="security_trust_boundary",
        location="py/tau/domain/verdict_record.py:300",
        counterexample="missing key defaulted to []",
        violated_invariant="axis_3_falsification requires explicit hypotheses and breaks",
    )

    # Positive control: REQUEST_CHANGES + fail + valid break passes with require_approve=False
    valid_rc = _valid_record(
        verdict="REQUEST_CHANGES",
        unresolved_blockers=1,
        axis_1_2_checked=False,
        checklist=ModelEvidenceChecklist(False, False, False),
        lenses=(),
        axis_3_verdict="fail",
        breaks=(valid_break,),
    )
    assert (
        validate_verdict_record(
            valid_rc,
            pr_number=811,
            head_sha=PR_811_HEAD_SHA,
            pr_author="e0da-tau[bot]",
            pr_body=VALID_PR_BODY,
            require_approve=False,
        )
        == ()
    )

    # Negative controls with require_approve=False
    for label, body in (
        (
            "rc_fail_empty_breaks",
            _valid_record(
                verdict="REQUEST_CHANGES",
                lenses=(),
                axis_3_verdict="fail",
                breaks=(),
            ),
        ),
        (
            "rc_pass_with_breaks",
            _valid_record(
                verdict="REQUEST_CHANGES",
                lenses=(),
                axis_3_verdict="pass",
                breaks=(valid_break,),
            ),
        ),
        (
            "comment_pass_with_breaks",
            _valid_record(
                verdict="COMMENT",
                lenses=(),
                axis_3_verdict="pass",
                breaks=(valid_break,),
            ),
        ),
        (
            "approve_with_blockers",
            _valid_record(verdict="APPROVE", unresolved_blockers=1, lenses=()),
        ),
        (
            "approve_unchecked_axis12",
            _valid_record(verdict="APPROVE", axis_1_2_checked=False, lenses=()),
        ),
        (
            "approve_incomplete_checklist",
            _valid_record(
                verdict="APPROVE",
                checklist=ModelEvidenceChecklist(True, False, True),
                lenses=(),
            ),
        ),
        (
            "approve_failed_axis3",
            _valid_record(
                verdict="APPROVE",
                lenses=(),
                axis_3_verdict="fail",
                breaks=(valid_break,),
            ),
        ),
    ):
        errs = validate_verdict_record(
            body,
            pr_number=811,
            head_sha=PR_811_HEAD_SHA,
            pr_author="e0da-tau[bot]",
            pr_body=VALID_PR_BODY,
            require_approve=False,
        )
        assert errs, f"expected unconditional rejection for {label} with require_approve=False"

    # Strict _parse_axis_3: omitted 'hypotheses' or 'breaks' keys must fail parsing
    parsed, errs = parse_verdict_record(_valid_record(lenses=("hostile_input",)))
    assert errs == () and parsed is not None
    base_payload = json.loads("\n".join(render_verdict_record_block(parsed).splitlines()[1:-1]))
    for missing_key in ("hypotheses", "breaks"):
        mutated = json.loads(json.dumps(base_payload))
        del mutated["axis_3_falsification"][missing_key]
        rec, p_errs = parse_verdict_record(json.dumps(mutated))
        assert rec is None and p_errs, f"expected parse error when omitting {missing_key!r}"


def test_required_lenses_enforced_when_require_approve_false_and_axis3_pass() -> None:
    """required_lenses/requires_red_team apply to axis_3 pass even when require_approve=False."""
    required: tuple[AttackLensId, ...] = ("security_trust_boundary", "hostile_input")
    valid_break = FalsificationBreak(
        lens_id="security_trust_boundary",
        location="py/tau/domain/verdict_record.py:506",
        counterexample="missing hypotheses accepted on pass",
        violated_invariant="required_lenses enforced on axis_3 pass regardless of require_approve",
    )

    # Negative controls: axis_3_verdict='pass' with hypotheses=[] rejected across verdicts
    for verdict_val in ("APPROVE", "COMMENT", "REQUEST_CHANGES"):
        body = _valid_record(
            verdict=verdict_val,
            lenses=(),
            axis_3_verdict="pass",
            breaks=(),
        )
        errs = validate_verdict_record(
            body,
            pr_number=811,
            head_sha=PR_811_HEAD_SHA,
            pr_author="e0da-tau[bot]",
            pr_body=VALID_PR_BODY,
            required_lenses=required,
            requires_red_team=True,
            require_approve=False,
        )
        assert any("missing falsification hypotheses for required lenses" in e for e in errs), (
            f"expected required_lenses rejection for {verdict_val} with axis_3_verdict='pass'"
        )

    # Positive control: REQUEST_CHANGES + axis_3_verdict='fail' + valid break passes
    valid_rc = _valid_record(
        verdict="REQUEST_CHANGES",
        unresolved_blockers=1,
        axis_1_2_checked=False,
        checklist=ModelEvidenceChecklist(False, False, False),
        lenses=(),
        axis_3_verdict="fail",
        breaks=(valid_break,),
    )
    assert (
        validate_verdict_record(
            valid_rc,
            pr_number=811,
            head_sha=PR_811_HEAD_SHA,
            pr_author="e0da-tau[bot]",
            pr_body=VALID_PR_BODY,
            required_lenses=required,
            requires_red_team=True,
            require_approve=False,
        )
        == ()
    )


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
