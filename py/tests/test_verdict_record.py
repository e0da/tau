"""Structured verdict record & Axis 3 enforcement tests (#535, #668, #772, #811 regression)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tau.app import pr as pr_app
from tau.app.pr import review as pr_review
from tau.contracts.ci import CheckRun
from tau.contracts.pr import Review
from tau.domain.attack_lenses import (
    ALL_ATTACK_LENSES,
    AttackLensId,
    FalsificationBreak,
    FalsificationEvidence,
    FalsificationHypothesis,
    select_attack_lenses,
)
from tau.domain.pr_gate import (
    REVIEW_CHECK_NAME,
    PullRequest,
    evaluate_pr,
    evaluate_ready_guard,
    validate_pr_verdict_record,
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
from tau.testing.fakes.git import FakeGit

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
    "- **Passing checks (Green):** Ran pytest and model checks.\n\n"
    "## Defenses\n- Defense: none added\n\n"
    "## Principles Cited\n- Explicit authority (#665, #772).\n"
)


class _FakePoster:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def create(
        self,
        repo: str,
        pr_number: int,
        *,
        token: str,
        commit_id: str,
        event: str,
        body: str,
    ) -> int:
        self.calls.append(
            {
                "repo": repo,
                "pr_number": pr_number,
                "token": token,
                "commit_id": commit_id,
                "event": event,
                "body": body,
            }
        )
        return 0


class _FakeChecks:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create(self, repo: str, *, token: str, fields: dict[str, str]) -> int:
        self.calls.append({"repo": repo, "token": token, "fields": dict(fields)})
        return 0

    def runs(
        self,
        repo: str,
        *,
        ref: str,
        name: str,
        token: str,
        since: datetime,
    ) -> list[CheckRun]:
        del repo, ref, name, token, since
        return []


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
    return f"Reviewer: {reviewer}\n\n{render_verdict_record_block(record)}"


def _make_pr(  # noqa: PLR0913
    *,
    body: str = VALID_PR_BODY,
    head_sha: str = PR_811_HEAD_SHA,
    author: str = "e0da-tau[bot]",
    check_summary: str | None = None,
    review_body: str | None = None,
    review_commit: str | None = None,
    files: tuple[str, ...] = PR_811_TOUCHED_PATHS,
) -> PullRequest:
    rollup: list[dict[str, object]] = [
        {
            "__typename": "CheckRun",
            "name": "ci / tau CI",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
        }
    ]
    if check_summary is not None:
        rollup.append(
            {
                "__typename": "CheckRun",
                "name": REVIEW_CHECK_NAME,
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "headSha": head_sha,
                "output": {"summary": check_summary},
            }
        )
    reviews: tuple[dict[str, object], ...] = ()
    if review_body is not None:
        reviews = (
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": review_body,
                "commit": {"oid": review_commit or head_sha},
                "submittedAt": "2026-12-29T06:55:07Z",
            },
        )
    return PullRequest(
        author_login=author,
        is_draft=False,
        mergeable="MERGEABLE",
        merge_state_status="CLEAN",
        review_decision="APPROVED",
        base_ref_name="main",
        base_ref_oid="0" * 40,
        head_ref_oid=head_sha,
        body=body,
        files=tuple({"path": p} for p in files),
        status_check_rollup=tuple(rollup),
        reviews=reviews,
        unresolved_threads=0,
    )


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

    valid_json_block = render_verdict_record_block(parsed).replace(
        "```tau-verdict-record", "```json"
    )
    malformed_then_valid = f"```tau-verdict-record\n{{bad json\n```\n\n{valid_json_block}"
    rec_mal, mal_errs = parse_verdict_record(malformed_then_valid)
    assert rec_mal is None and any("malformed verdict record JSON" in e for e in mal_errs)

    two_blocks = f"{render_verdict_record_block(parsed)}\n\n{valid_json_block}"
    rec_dup, dup_errs = parse_verdict_record(two_blocks)
    assert rec_dup is None and any("ambiguous verdict record" in e for e in dup_errs)


def test_pr_811_escaped_short_comment_rejected_on_write_and_gate_sides(capsys: Any) -> None:
    """Regression for https://github.com/e0da/tau/pull/811#pullrequestreview-6541192526."""
    poster = _FakePoster()
    checks = _FakeChecks()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok", checks=checks)

    # 1. Write side: posting green `tau / review` with #811's short comment MUST fail closed
    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=811,
        commit_id=PR_811_HEAD_SHA,
        event="APPROVE",
        body=PR_811_ESCAPED_SHORT_COMMENT,
        as_check_run=True,
        authority_mode="three_principal",
        pr_author="e0da-tau[bot]",
        expected_reviewer="e0da-review[bot]",
        pr_body=VALID_PR_BODY,
        touched_paths=PR_811_TOUCHED_PATHS,
        ports=ports,
    )
    assert rc == 1
    assert checks.calls == []
    assert poster.calls == []
    assert "missing structured verdict record block" in capsys.readouterr().err

    # 2. Read/gate side: Ready and Merge MUST reject #811's short comment even with green check
    pr_811 = _make_pr(
        check_summary=PR_811_ESCAPED_SHORT_COMMENT,
        review_body=PR_811_ESCAPED_SHORT_COMMENT,
    )
    gate_errors = validate_pr_verdict_record(pr_811, pr_number=811)
    assert any("missing structured verdict record block" in err for err in gate_errors)
    assert evaluate_ready_guard(
        pr_811,
        authority_mode="three_principal",
        pr_number=811,
    )
    assert evaluate_pr(
        pr_811,
        allow_draft=False,
        authority_mode="three_principal",
        pr_number=811,
    )


def test_valid_verdict_record_passes_write_side_and_ready_merge_gates_with_axis3_lenses() -> None:
    """Positive control: valid verdict record covering required Axis 3 lenses passes both sides."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    assert selection.tier == "tier_2"
    assert selection.requires_red_team is True

    valid_body = _valid_record(lenses=selection.lens_ids)
    poster = _FakePoster()
    checks = _FakeChecks()
    ports = pr_review.ReviewPorts(reviews=poster, token=lambda: "app-tok", checks=checks)

    rc = pr_review.create(
        repo="e0da/tau",
        pr_number=811,
        commit_id=PR_811_HEAD_SHA,
        event="APPROVE",
        body=valid_body,
        as_check_run=True,
        authority_mode="three_principal",
        pr_author="e0da-tau[bot]",
        expected_reviewer="e0da-review[bot]",
        pr_body=VALID_PR_BODY,
        touched_paths=PR_811_TOUCHED_PATHS,
        ports=ports,
    )
    assert rc == 0
    assert len(poster.calls) == 1
    assert poster.calls[0]["event"] == "COMMENT"
    assert poster.calls[0]["body"] == valid_body
    assert len(checks.calls) == 1
    assert checks.calls[0]["fields"]["conclusion"] == "success"

    pr_ok = _make_pr(
        check_summary=checks.calls[0]["fields"]["output[summary]"],
        review_body=poster.calls[0]["body"],
    )
    assert validate_pr_verdict_record(pr_ok, pr_number=811) == []
    assert (
        evaluate_ready_guard(
            pr_ok,
            authority_mode="three_principal",
            pr_number=811,
        )
        == []
    )
    assert (
        evaluate_pr(
            pr_ok,
            allow_draft=False,
            authority_mode="three_principal",
            pr_number=811,
        )
        == []
    )


def test_app_entrypoints_unconditionally_enforce_verdict_record_at_ready_merge_and_guard(
    capsys: Any,
) -> None:
    """`pr.ready`, `pr.merge`, and `pr.check --ready-guard` reject #811 short comments."""

    class _FakeForge:
        def __init__(self, pr: PullRequest) -> None:
            self._pr = pr
            self.marked_ready: list[int] = []
            self.merged: list[tuple[int, str]] = []

        def view_pr(self, pr_number: int) -> PullRequest:
            del pr_number
            return self._pr

        def stack_prs(self, pr_number: int) -> list[int]:
            return [pr_number]

        def reviews(self, pr_number: int) -> list[Review]:
            del pr_number
            return []

        def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
            del pr_number, head_sha, body
            return 0

        def mark_ready(self, pr_number: int) -> int:
            self.marked_ready.append(pr_number)
            return 0

        def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
            self.merged.append((pr_number, head_sha))
            return 0

    bad_pr = _make_pr(
        check_summary=PR_811_ESCAPED_SHORT_COMMENT,
        review_body=PR_811_ESCAPED_SHORT_COMMENT,
    )
    bad_forge = _FakeForge(bad_pr)
    assert pr_app.ready(811, gh=bad_forge, git=FakeGit(())) == 1
    assert bad_forge.marked_ready == []
    assert "missing structured verdict record block" in capsys.readouterr().err

    assert pr_app.merge(811, gh=bad_forge, git=FakeGit(())) == 1
    assert bad_forge.merged == []
    assert "missing structured verdict record block" in capsys.readouterr().err

    assert pr_app.check(811, ready_guard=True, gh=bad_forge, git=FakeGit(())) == 1
    assert "missing structured verdict record block" in capsys.readouterr().err

    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    valid_811 = _valid_record(lenses=selection.lens_ids)
    good_pr = _make_pr(check_summary=valid_811, review_body=valid_811)
    good_forge = _FakeForge(good_pr)
    assert pr_app.ready(811, gh=good_forge, git=FakeGit(())) == 0
    assert good_forge.marked_ready == [811]
    assert pr_app.merge(811, gh=good_forge, git=FakeGit(())) == 0
    assert good_forge.merged == [(811, PR_811_HEAD_SHA)]
    assert pr_app.check(811, ready_guard=True, gh=good_forge, git=FakeGit(())) == 0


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


class _CliForge:
    def __init__(self, pr: PullRequest) -> None:
        self._pr = pr
        self.marked_ready = False

    def view_pr(self, pr_number: int) -> PullRequest:
        del pr_number
        return self._pr

    def stack_prs(self, pr_number: int) -> list[int]:
        return [pr_number]

    def reviews(self, pr_number: int) -> list[Review]:
        del pr_number
        return []

    def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
        del pr_number, head_sha, body
        return 0

    def mark_ready(self, pr_number: int) -> int:
        del pr_number
        self.marked_ready = True
        return 0

    def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
        del pr_number, head_sha
        return 0


def test_cli_pr_ready_and_ready_guard_reject_pr_811_short_comment(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Real CLI entrypoints (`tau pr ready`, `tau pr check --ready-guard`) reject #811 prose."""
    from tau import composition
    from tau.entrypoints.cli import main as cli_main

    pr_811_draft = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=PR_811_HEAD_SHA,
        is_draft=True,
        merge_state_status="CLEAN",
        review_decision="APPROVED",
        unresolved_threads=0,
        body=VALID_PR_BODY,
        files=({"path": "py/tau/app/pr/review.py"},),
        status_check_rollup=(
            {
                "__typename": "CheckRun",
                "name": "ci / tau CI",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
            },
            {
                "__typename": "CheckRun",
                "name": REVIEW_CHECK_NAME,
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "output": {"summary": PR_811_ESCAPED_SHORT_COMMENT},
            },
        ),
    )

    active_forge: list[_CliForge] = [_CliForge(pr_811_draft)]

    def _fake_pr_forge(*, repo: str | None = None, authority_mode: str | None = None) -> _CliForge:
        del repo, authority_mode
        return active_forge[0]

    def _fake_subprocess_gh(*, repo: str | None = None) -> _CliForge:
        del repo
        return active_forge[0]

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "git", lambda: FakeGit(()))
    monkeypatch.setattr(composition, "pr_forge", _fake_pr_forge)
    monkeypatch.setattr(pr_app, "SubprocessGh", _fake_subprocess_gh)

    with pytest.raises(SystemExit) as ready_exc:
        cli_main(["pr", "ready", "811", "--repo", "e0da/tau"])
    assert ready_exc.value.code == 1
    assert not active_forge[0].marked_ready
    assert "verdict record" in capsys.readouterr().err.lower()

    active_forge[0] = _CliForge(
        PullRequest(
            author_login="e0da-tau[bot]",
            base_ref_name="main",
            head_ref_oid=PR_811_HEAD_SHA,
            is_draft=False,
            merge_state_status="CLEAN",
            review_decision="APPROVED",
            unresolved_threads=0,
            body=VALID_PR_BODY,
            files=({"path": "py/tau/app/pr/review.py"},),
            status_check_rollup=pr_811_draft.status_check_rollup,
        )
    )
    with pytest.raises(SystemExit) as guard_exc:
        cli_main(["pr", "check", "811", "--ready-guard", "--repo", "e0da/tau"])
    assert guard_exc.value.code == 1
    assert "verdict record" in capsys.readouterr().err.lower()


def _make_rest_gh_runner(
    *,
    is_draft: bool,
    review_check_run: dict[str, object],
    reviews: list[dict[str, object]] | None = None,
) -> Any:
    pr_payload = {
        "author": {"login": "e0da-tau[bot]"},
        "baseRefName": "main",
        "baseRefOid": "0" * 40,
        "body": VALID_PR_BODY,
        "commits": [{"oid": PR_811_HEAD_SHA}],
        "files": [{"path": p} for p in PR_811_TOUCHED_PATHS],
        "headRefName": "feat/verdict-record",
        "headRefOid": PR_811_HEAD_SHA,
        "isDraft": is_draft,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "reviewDecision": "APPROVED",
        "reviews": list(reviews) if reviews is not None else [],
        "state": "OPEN",
    }
    threads_payload: dict[str, object] = {
        "data": {
            "repository": {
                "pullRequest": {
                    "reviewThreads": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [],
                    }
                }
            }
        }
    }
    ci_check_run = {
        "id": 100,
        "name": "ci / tau CI",
        "head_sha": PR_811_HEAD_SHA,
        "status": "completed",
        "conclusion": "success",
        "started_at": "2026-12-29T06:50:00Z",
        "completed_at": "2026-12-29T06:54:00Z",
        "app": {"id": 15368, "slug": "github-actions", "name": "GitHub Actions"},
    }
    rules_payload = [
        {
            "type": "required_status_checks",
            "parameters": {
                "required_status_checks": [
                    {"context": "ci / tau CI", "integration_id": 15368},
                    {"context": REVIEW_CHECK_NAME, "integration_id": 999001},
                ]
            },
        }
    ]
    pull_item = {
        "number": 811,
        "head": {"ref": "feat/verdict-record", "repo": {"full_name": "e0da/tau"}},
        "base": {"ref": "main", "repo": {"full_name": "e0da/tau"}},
    }
    exact_responses: dict[tuple[str, ...], str] = {
        ("gh", "pr", "view"): json.dumps(pr_payload),
        ("gh", "pr", "ready"): "",
        ("gh", "api", "graphql"): json.dumps(threads_payload),
        ("gh", "api", "repos/e0da/tau/rules/branches/main"): json.dumps(rules_payload),
    }

    def _run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        del kwargs
        key = tuple(argv[:3])
        if key in exact_responses:
            return subprocess.CompletedProcess(argv, 0, stdout=exact_responses[key], stderr="")
        if key == ("gh", "api", "--paginate") and "/pulls?state=open" in argv[3]:
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(pull_item), stderr="")
        if key == ("gh", "api", "--paginate") and "/check-runs?per_page=100" in argv[3]:
            lines = "\n".join((json.dumps(ci_check_run), json.dumps(review_check_run)))
            return subprocess.CompletedProcess(argv, 0, stdout=lines, stderr="")
        raise AssertionError(f"unexpected gh argv: {argv!r}")

    return _run


def test_composed_subprocess_gh_rest_output_summary_positive_and_negative_controls(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Composed SubprocessGh REST check-runs -> pr.ready & pr.check --ready-guard (#535 + #825)."""
    from tau.adapters.gh_pr import SubprocessGh

    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    valid_summary = _valid_record(lenses=selection.lens_ids)
    base_review_run: dict[str, object] = {
        "id": 200,
        "name": REVIEW_CHECK_NAME,
        "head_sha": PR_811_HEAD_SHA,
        "status": "completed",
        "conclusion": "success",
        "started_at": "2026-12-29T06:55:00Z",
        "completed_at": "2026-12-29T06:55:07Z",
        "app": {"id": 999001, "slug": "e0da-review", "name": "e0da-review"},
    }

    # 1. Positive: REST output.summary + matching exact-head COMMENT review passes ready & guard
    good_run = {**base_review_run, "output": {"title": "Cold Review", "summary": valid_summary}}
    good_reviews = [
        {
            "author": {"login": "e0da-review"},
            "state": "COMMENTED",
            "body": valid_summary,
            "commit": {"oid": PR_811_HEAD_SHA},
            "submittedAt": "2026-12-29T06:55:07Z",
        }
    ]
    gh_ready_ok = SubprocessGh(
        run=_make_rest_gh_runner(is_draft=True, review_check_run=good_run, reviews=good_reviews),
        repo="e0da/tau",
    )
    assert pr_app.ready(811, gh=gh_ready_ok, git=FakeGit(())) == 0
    gh_guard_ok = SubprocessGh(
        run=_make_rest_gh_runner(is_draft=False, review_check_run=good_run, reviews=good_reviews),
        repo="e0da/tau",
    )
    assert pr_app.check(811, ready_guard=True, gh=gh_guard_ok, git=FakeGit(())) == 0

    # 2. Negative: missing output.summary, invalid #811 prose, stale record head, wrong run head
    negatives: tuple[tuple[str, dict[str, object], str], ...] = (
        ("missing_output", dict(base_review_run), "missing structured verdict record"),
        (
            "invalid_prose",
            {**base_review_run, "output": {"summary": PR_811_ESCAPED_SHORT_COMMENT}},
            "missing structured verdict record block",
        ),
        (
            "nonmatching_record_head",
            {
                **base_review_run,
                "output": {"summary": _valid_record(head_sha="1" * 40, lenses=selection.lens_ids)},
            },
            "stale verdict record: head_sha",
        ),
        (
            "nonmatching_check_run_head",
            {
                **base_review_run,
                "head_sha": "1" * 40,
                "output": {"summary": valid_summary},
            },
            "missing structured verdict record",
        ),
    )
    for label, bad_run, expected_err in negatives:
        gh_bad = SubprocessGh(
            run=_make_rest_gh_runner(is_draft=True, review_check_run=bad_run),
            repo="e0da/tau",
        )
        assert pr_app.ready(811, gh=gh_bad, git=FakeGit(())) == 1, label
        assert expected_err in capsys.readouterr().err, label

        gh_guard_bad = SubprocessGh(
            run=_make_rest_gh_runner(is_draft=False, review_check_run=bad_run),
            repo="e0da/tau",
        )
        assert pr_app.check(811, ready_guard=True, gh=gh_guard_bad, git=FakeGit(())) == 1, label
        assert expected_err in capsys.readouterr().err, label


def test_pr_833_review_selection_blocks_author_forgery_and_ignores_later_human_lgtm() -> None:
    """#833 Blocker 1: human LGTM does not shadow bot verdict record; author forgery rejected."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    valid_body = _valid_record(lenses=selection.lens_ids, reviewer="e0da-review[bot]")

    # Positive: bot APPROVED with valid verdict record, later maintainer APPROVED "LGTM"
    pr_multi = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=PR_811_HEAD_SHA,
        is_draft=False,
        mergeable="MERGEABLE",
        merge_state_status="CLEAN",
        review_decision="APPROVED",
        unresolved_threads=0,
        body=VALID_PR_BODY,
        files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
        reviews=(
            {
                "author": {"login": "maintainer"},
                "state": "APPROVED",
                "body": "LGTM",
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:05:00Z",
            },
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "APPROVED",
                "body": valid_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
        ),
    )
    assert validate_pr_verdict_record(pr_multi, pr_number=811, authority_mode="review_quorum") == []

    # Negative: PR author posts COMMENTED review forging e0da-review[bot] verdict record
    pr_author_forged = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=PR_811_HEAD_SHA,
        is_draft=False,
        body=VALID_PR_BODY,
        files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
        reviews=(
            {
                "author": {"login": "e0da-tau[bot]"},
                "state": "COMMENTED",
                "body": valid_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
        ),
    )
    errs_forged = validate_pr_verdict_record(
        pr_author_forged, pr_number=811, authority_mode="review_quorum"
    )
    assert any("missing structured verdict record" in e for e in errs_forged)

    # Negative: non-author APPROVED review spoofing a different reviewer identity in record JSON
    pr_wrong_actor = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=PR_811_HEAD_SHA,
        is_draft=False,
        body=VALID_PR_BODY,
        files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
        reviews=(
            {
                "author": {"login": "rogue-user"},
                "state": "APPROVED",
                "body": valid_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
        ),
    )
    errs_wrong = validate_pr_verdict_record(
        pr_wrong_actor, pr_number=811, authority_mode="review_quorum"
    )
    assert any("wrong reviewer identity" in e for e in errs_wrong)


def test_pr_833_pinned_app_id_and_completed_status_filter_spoofed_review_check_run() -> None:
    """#833 Blocker 2: unpinned non-Actions App spoofing output.summary is filtered out."""
    from tau.domain.pr_gate import RequiredCheck

    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    valid_body = _valid_record(lenses=selection.lens_ids)
    pinned = (RequiredCheck(context=REVIEW_CHECK_NAME, integration_id=999001),)

    pr_spoofed = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=PR_811_HEAD_SHA,
        is_draft=False,
        body=VALID_PR_BODY,
        files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
        status_check_rollup=(
            {
                "__typename": "CheckRun",
                "name": REVIEW_CHECK_NAME,
                "workflowName": "",
                "appId": 777777,
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-29T07:10:00Z",
                "headSha": PR_811_HEAD_SHA,
                "output": {"summary": valid_body},
            },
        ),
    )
    errs_spoof = validate_pr_verdict_record(pr_spoofed, pr_number=811, required_checks=pinned)
    assert any("missing structured verdict record" in e for e in errs_spoof)

    pr_in_progress = PullRequest(
        author_login="e0da-tau[bot]",
        base_ref_name="main",
        head_ref_oid=PR_811_HEAD_SHA,
        is_draft=False,
        body=VALID_PR_BODY,
        files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
        status_check_rollup=(
            {
                "__typename": "CheckRun",
                "name": REVIEW_CHECK_NAME,
                "workflowName": "",
                "appId": 999001,
                "status": "IN_PROGRESS",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-29T07:10:00Z",
                "headSha": PR_811_HEAD_SHA,
                "output": {"summary": valid_body},
            },
        ),
    )
    errs_prog = validate_pr_verdict_record(pr_in_progress, pr_number=811, required_checks=pinned)
    assert any("missing structured verdict record" in e for e in errs_prog)


def test_pr_833_downstack_short_prose_blocks_upstack_ready(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """#833 Blocker 3: downstack PR lacking verdict record blocks upstack `tau pr ready`."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    downstack_bad = _make_pr(check_summary=PR_811_ESCAPED_SHORT_COMMENT)
    upstack_good = _make_pr(check_summary=_valid_record(pr_number=812, lenses=selection.lens_ids))

    class _StackForge:
        def __init__(self) -> None:
            self.marked: list[int] = []

        def view_pr(self, pr_number: int) -> PullRequest:
            return downstack_bad if pr_number == 811 else upstack_good

        def stack_prs(self, pr_number: int) -> list[int]:
            del pr_number
            return [811, 812]

        def reviews(self, pr_number: int) -> list[Review]:
            del pr_number
            return []

        def approve(self, pr_number: int, *, head_sha: str, body: str) -> int:
            del pr_number, head_sha, body
            return 0

        def mark_ready(self, pr_number: int) -> int:
            self.marked.append(pr_number)
            return 0

        def merge_pr(self, pr_number: int, *, head_sha: str) -> int:
            del pr_number, head_sha
            return 0

    forge = _StackForge()
    assert pr_app.ready(812, gh=forge, git=FakeGit(())) == 1
    assert forge.marked == []
    err = capsys.readouterr().err
    assert "Downstack PR #811" in err and "missing structured verdict record block" in err


def test_pr_833_cli_pr_review_create_fetches_metadata_and_rejects_empty_axis3_or_stale_body(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """#833 Blocker 4 + Pass 2 Blocker 1: reviewer-only pr_reader (never pr_forge) & exit 6."""
    from tau import composition
    from tau.entrypoints.cli import main as cli_main

    pr_811 = _make_pr()
    checks = _FakeChecks()
    poster = _FakePoster()
    seen_tokens: list[str] = []
    active_token: list[str | None] = [None]
    active_fail = [False]

    def _forbid_pr_forge(*, repo: str | None = None, authority_mode: str | None = None) -> Any:
        del repo, authority_mode
        pytest.fail("_cmd_pr_review must never call composition.pr_forge (integrator token)")

    def _fake_pr_reader(pr_number: int, token: str) -> PullRequest:
        del pr_number
        seen_tokens.append(token)
        if active_fail[0]:
            raise RuntimeError("gh api failed")
        return pr_811

    def _fake_ports(*, repo: str | None = None) -> pr_review.ReviewPorts:
        del repo
        return pr_review.ReviewPorts(
            reviews=poster,
            token=lambda: active_token[0],
            checks=checks,
            pr_reader=_fake_pr_reader,
        )

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "pr_forge", _forbid_pr_forge)
    monkeypatch.setattr(composition, "pr_review_ports", _fake_ports)

    # 0. Missing review_token exits AUTH_REQUIRED_EXIT (6) without calling pr_forge or pr_reader
    with pytest.raises(SystemExit) as exc_no_tok:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                "e0da/tau",
                "--pr",
                "811",
                "--commit-id",
                PR_811_HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                _valid_record(lenses=()),
            ]
        )
    assert exc_no_tok.value.code == pr_review.AUTH_REQUIRED_EXIT
    assert seen_tokens == []
    assert checks.calls == []
    capsys.readouterr()

    active_token[0] = "review-app-tok"

    # 1. Empty Axis 3 lenses on Tier-2 touched paths MUST fail closed using review-app token
    empty_lenses_body = _valid_record(lenses=())
    with pytest.raises(SystemExit) as exc_axis3:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                "e0da/tau",
                "--pr",
                "811",
                "--commit-id",
                PR_811_HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                empty_lenses_body,
            ]
        )
    assert exc_axis3.value.code == 1
    assert seen_tokens == ["review-app-tok"]
    assert checks.calls == []
    assert "missing falsification hypotheses" in capsys.readouterr().err

    # 2. Mismatched pr_body_sha256 MUST fail closed
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    stale_body_record = _valid_record(lenses=selection.lens_ids, pr_body="different body")
    with pytest.raises(SystemExit) as exc_body:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                "e0da/tau",
                "--pr",
                "811",
                "--commit-id",
                PR_811_HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                stale_body_record,
            ]
        )
    assert exc_body.value.code == 1
    assert checks.calls == []
    assert "PR body/evidence changed since review" in capsys.readouterr().err

    # 3. Metadata fetch failure MUST fail closed
    active_fail[0] = True
    valid_body = _valid_record(lenses=selection.lens_ids)
    with pytest.raises(SystemExit) as exc_meta:
        cli_main(
            [
                "pr",
                "review",
                "create",
                "--repo",
                "e0da/tau",
                "--pr",
                "811",
                "--commit-id",
                PR_811_HEAD_SHA,
                "--event",
                "APPROVE",
                "--check-run",
                "--body",
                valid_body,
            ]
        )
    assert exc_meta.value.code == 1
    assert checks.calls == []
    assert "failed to fetch PR metadata" in capsys.readouterr().err


def test_pr_833_cli_three_principal_passes_system_model_into_ready_merge_and_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#833 Blocker 5: three_principal CLI entrypoints thread composition.system_model()."""
    from tau import composition
    from tau.entrypoints.cli import main as cli_main

    loaded_calls: list[str] = []
    real_model = composition.system_model().load_model()

    class _SpyModelPort:
        def load_model(self, repo_root: Path | None = None) -> Any:
            del repo_root
            loaded_calls.append("loaded")
            return real_model

    selection = select_attack_lenses(PR_811_TOUCHED_PATHS, model=real_model)
    valid_811 = _valid_record(lenses=selection.lens_ids)
    good_pr = _make_pr(check_summary=valid_811, review_body=valid_811)
    forge = _CliForge(good_pr)

    def _fake_forge(*, repo: str | None = None, authority_mode: str | None = None) -> _CliForge:
        del repo, authority_mode
        return forge

    def _fake_subprocess_gh(*, repo: str | None = None) -> _CliForge:
        del repo
        return forge

    monkeypatch.setattr(composition, "pr_authority_mode", lambda: "three_principal")
    monkeypatch.setattr(composition, "system_model", lambda: _SpyModelPort())
    monkeypatch.setattr(composition, "git", lambda: FakeGit(()))
    monkeypatch.setattr(composition, "pr_forge", _fake_forge)
    monkeypatch.setattr(pr_app, "SubprocessGh", _fake_subprocess_gh)

    for argv in (
        ["pr", "ready", "811", "--repo", "e0da/tau"],
        ["pr", "merge", "811"],
        ["pr", "check", "811", "--ready-guard", "--repo", "e0da/tau"],
    ):
        with pytest.raises(SystemExit) as exc:
            cli_main(argv)
        assert exc.value.code == 0, argv
    assert len(loaded_calls) == 3


def test_pr_840_three_principal_requires_matching_exact_head_comment_review() -> None:
    """#840: three_principal rejects check-run-only or mismatched/stale/wrong-author reviews."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    valid_body = _valid_record(lenses=selection.lens_ids)

    def _pr_with_reviews(reviews: tuple[dict[str, object], ...]) -> PullRequest:
        return PullRequest(
            author_login="e0da-tau[bot]",
            is_draft=False,
            mergeable="MERGEABLE",
            merge_state_status="CLEAN",
            review_decision="APPROVED",
            base_ref_name="main",
            base_ref_oid="0" * 40,
            head_ref_oid=PR_811_HEAD_SHA,
            body=VALID_PR_BODY,
            files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
            status_check_rollup=(
                {
                    "__typename": "CheckRun",
                    "name": "ci / tau CI",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                },
                {
                    "__typename": "CheckRun",
                    "name": REVIEW_CHECK_NAME,
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "headSha": PR_811_HEAD_SHA,
                    "output": {"summary": valid_body},
                },
            ),
            reviews=reviews,
            unresolved_threads=0,
        )

    # 1. Negative: check-run-only with NO timeline reviews -> rejected across gate & guard
    pr_check_only = _pr_with_reviews(())
    for errs in (
        validate_pr_verdict_record(pr_check_only, pr_number=811, authority_mode="three_principal"),
        evaluate_pr(
            pr_check_only, allow_draft=True, authority_mode="three_principal", pr_number=811
        ),
        evaluate_ready_guard(pr_check_only, authority_mode="three_principal", pr_number=811),
    ):
        assert any("visible exact-head COMMENT PR review" in e for e in errs), errs

    # 2. Negative matrix: stale head, mismatched body digest, wrong reviewer, non-APPROVE,
    #    mismatched PR number, unauthorized author, PR author forgery, native APPROVED state
    negatives: tuple[tuple[str, dict[str, object], str], ...] = (
        (
            "stale_commit_oid",
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": valid_body,
                "commit": {"oid": "1" * 40},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "visible exact-head COMMENT PR review",
        ),
        (
            "stale_record_head_sha",
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": _valid_record(head_sha="1" * 40, lenses=selection.lens_ids),
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "head_sha",
        ),
        (
            "mismatched_pr_body_sha256",
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": _valid_record(pr_body="different body", lenses=selection.lens_ids),
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "pr_body_sha256",
        ),
        (
            "mismatched_reviewer_json",
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": _valid_record(reviewer="other-review[bot]", lenses=selection.lens_ids),
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "reviewer",
        ),
        (
            "non_approve_verdict",
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": _valid_record(verdict="COMMENT", lenses=selection.lens_ids),
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "verdict",
        ),
        (
            "mismatched_pr_number",
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "COMMENTED",
                "body": _valid_record(pr_number=999, lenses=selection.lens_ids),
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "pr_number",
        ),
        (
            "unauthorized_author",
            {
                "author": {"login": "rogue-user"},
                "state": "COMMENTED",
                "body": valid_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "visible exact-head COMMENT PR review",
        ),
        (
            "pr_author_forged",
            {
                "author": {"login": "e0da-tau[bot]"},
                "state": "COMMENTED",
                "body": valid_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "visible exact-head COMMENT PR review",
        ),
        (
            "native_approved_state_not_comment",
            {
                "author": {"login": "e0da-review[bot]"},
                "state": "APPROVED",
                "body": valid_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            "visible exact-head COMMENT PR review",
        ),
    )
    for label, bad_review, expected_substr in negatives:
        bad_pr = _pr_with_reviews((bad_review,))
        errs = validate_pr_verdict_record(bad_pr, pr_number=811, authority_mode="three_principal")
        assert any(expected_substr in e for e in errs), (label, errs)
        assert evaluate_ready_guard(bad_pr, authority_mode="three_principal", pr_number=811), label

    # 3. Positive: exact-head COMMENTED/COMMENT from e0da-review[bot] or GraphQL e0da-review passes
    for login, state in (
        ("e0da-review[bot]", "COMMENTED"),
        ("e0da-review", "COMMENTED"),
        ("e0da-review[bot]", "COMMENT"),
    ):
        ok_pr = _pr_with_reviews(
            (
                {
                    "author": {"login": login},
                    "state": state,
                    "body": valid_body,
                    "commit": {"oid": PR_811_HEAD_SHA},
                    "submittedAt": "2026-12-29T07:00:00Z",
                },
            )
        )
        assert (
            validate_pr_verdict_record(ok_pr, pr_number=811, authority_mode="three_principal") == []
        )
        assert (
            evaluate_pr(ok_pr, allow_draft=False, authority_mode="three_principal", pr_number=811)
            == []
        )
        assert evaluate_ready_guard(ok_pr, authority_mode="three_principal", pr_number=811) == []


def test_pr_840_model_reviewer_identity_and_impostor_suffix_rejection() -> None:
    """#840 live contract: model identity != GitHub App transport actor; reject impostors."""
    selection = select_attack_lenses(PR_811_TOUCHED_PATHS)
    model_body = (
        f"Reviewer: gemini-4-neon-medium\n\n"
        f"{_valid_record(reviewer='gemini-4-neon-medium', lenses=selection.lens_ids)}"
    )

    def _pr_with(
        reviews: tuple[dict[str, object], ...],
        *,
        app_slug: str = "e0da-review",
    ) -> PullRequest:
        return PullRequest(
            author_login="e0da-tau[bot]",
            is_draft=False,
            mergeable="MERGEABLE",
            merge_state_status="CLEAN",
            review_decision="APPROVED",
            base_ref_name="main",
            base_ref_oid="0" * 40,
            head_ref_oid=PR_811_HEAD_SHA,
            body=VALID_PR_BODY,
            files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
            status_check_rollup=(
                {
                    "__typename": "CheckRun",
                    "name": "ci / tau CI",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                },
                {
                    "__typename": "CheckRun",
                    "name": REVIEW_CHECK_NAME,
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "appId": 999001,
                    "appSlug": app_slug,
                    "headSha": PR_811_HEAD_SHA,
                    "output": {"summary": model_body},
                },
            ),
            reviews=reviews,
            unresolved_threads=0,
        )

    # 1. Positive: real live split (author=e0da-review[bot] or e0da-review,
    #    record.reviewer=gemini-4-neon-medium, line 1 Reviewer: gemini-4-neon-medium) -> ACCEPTED
    for actor in ("e0da-review[bot]", "e0da-review"):
        pr_ok = _pr_with(
            (
                {
                    "author": {"login": actor},
                    "state": "COMMENTED",
                    "body": model_body,
                    "commit": {"oid": PR_811_HEAD_SHA},
                    "submittedAt": "2026-12-29T07:00:00Z",
                },
            )
        )
        assert (
            validate_pr_verdict_record(pr_ok, pr_number=811, authority_mode="three_principal") == []
        )
        assert evaluate_ready_guard(pr_ok, authority_mode="three_principal", pr_number=811) == []

    # 2. Negative: impostor-suffix actors (evil-review[bot], spoof-review) -> REJECTED
    for impostor in ("evil-review[bot]", "spoof-review"):
        pr_impostor = _pr_with(
            (
                {
                    "author": {"login": impostor},
                    "state": "COMMENTED",
                    "body": model_body,
                    "commit": {"oid": PR_811_HEAD_SHA},
                    "submittedAt": "2026-12-29T07:00:00Z",
                },
            )
        )
        errs = validate_pr_verdict_record(
            pr_impostor, pr_number=811, authority_mode="three_principal"
        )
        assert any("visible exact-head COMMENT PR review" in e for e in errs), (impostor, errs)

    # 3. Negative: superseded verdict (older matching APPROVE, newer non-matching verdict) -> REJECT
    superseded_record = _valid_record(
        reviewer="gemini-4-neon-medium", verdict="COMMENT", lenses=selection.lens_ids
    )
    superseded_body = f"Reviewer: gemini-4-neon-medium\n\n{superseded_record}"
    pr_superseded = _pr_with(
        (
            {
                "author": {"login": "e0da-review"},
                "state": "COMMENTED",
                "body": model_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
            {
                "author": {"login": "e0da-review"},
                "state": "COMMENTED",
                "body": superseded_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:05:00Z",
            },
        )
    )
    errs_sup = validate_pr_verdict_record(
        pr_superseded, pr_number=811, authority_mode="three_principal"
    )
    assert any("verdict" in e for e in errs_sup), errs_sup

    # 4. Negative: Reviewer: header disagrees, is absent, or is buried on line 2+ -> REJECTED
    raw_block = render_verdict_record_block(
        parse_verdict_record(model_body)[0]  # type: ignore[arg-type]
    )
    for label, bad_hdr_body in (
        ("wrong_header", f"Reviewer: wrong-model\n\n{raw_block}"),
        ("absent_header", raw_block),
        ("buried_header", f"Summary line\nReviewer: gemini-4-neon-medium\n\n{raw_block}"),
    ):
        pr_bad_hdr = _pr_with(
            (
                {
                    "author": {"login": "e0da-review"},
                    "state": "COMMENTED",
                    "body": bad_hdr_body,
                    "commit": {"oid": PR_811_HEAD_SHA},
                    "submittedAt": "2026-12-29T07:00:00Z",
                },
            )
        )
        errs_hdr = validate_pr_verdict_record(
            pr_bad_hdr, pr_number=811, authority_mode="three_principal"
        )
        assert any("Reviewer:" in e for e in errs_hdr), (label, errs_hdr)

    # 5. Negative: missing head_sha via real SubprocessGh._project_check_run adapter projection
    #    and missing commit on timeline review both fail closed in three_principal
    from tau.adapters.gh_pr import _project_check_run

    projected_no_head = _project_check_run(
        {
            "name": REVIEW_CHECK_NAME,
            "status": "completed",
            "conclusion": "success",
            "started_at": "2026-12-29T07:00:00Z",
            "completed_at": "2026-12-29T07:00:05Z",
            "app": {"id": 999001, "slug": "e0da-review", "name": "e0da-review"},
            "output": {"summary": model_body},
        }
    )
    assert "headSha" not in projected_no_head
    pr_no_check_head = PullRequest(
        author_login="e0da-tau[bot]",
        is_draft=False,
        mergeable="MERGEABLE",
        merge_state_status="CLEAN",
        review_decision="APPROVED",
        base_ref_name="main",
        base_ref_oid="0" * 40,
        head_ref_oid=PR_811_HEAD_SHA,
        body=VALID_PR_BODY,
        files=tuple({"path": p} for p in PR_811_TOUCHED_PATHS),
        status_check_rollup=(projected_no_head,),
        reviews=(
            {
                "author": {"login": "e0da-review"},
                "state": "COMMENTED",
                "body": model_body,
                "commit": {"oid": PR_811_HEAD_SHA},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
        ),
        unresolved_threads=0,
    )
    errs_no_check_head = validate_pr_verdict_record(
        pr_no_check_head, pr_number=811, authority_mode="three_principal"
    )
    assert any("missing structured verdict record" in e for e in errs_no_check_head)

    pr_no_timeline_commit = _pr_with(
        (
            {
                "author": {"login": "e0da-review"},
                "state": "COMMENTED",
                "body": model_body,
                "commit": {},
                "submittedAt": "2026-12-29T07:00:00Z",
            },
        )
    )
    errs_no_commit = validate_pr_verdict_record(
        pr_no_timeline_commit, pr_number=811, authority_mode="three_principal"
    )
    assert any("visible exact-head COMMENT PR review" in e for e in errs_no_commit)
