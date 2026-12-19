"""Executable BDD tests for docs/specs/stage-substance-gate.feature (#584, REQ-10)."""

from __future__ import annotations

from pathlib import Path

from tau.domain.spine_gate import evaluate_stage_substance, format_stage_substance_report

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_bdd_reject_spec_with_unsourced_requirements() -> None:
    spec = (
        "# Spec\n\n"
        "| ID | Requirement | Primary Source |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | Speak /v1/systemone | OmniJev README |\n"
        "| REQ-2 | Add magic mode | TBD |\n\n"
        "## Precedent\n\nChecked upstream repos.\n"
    )
    feature = (
        "Feature: Example\n  @live @REQ-1 @REQ-2\n  Scenario: Live check\n    Given a live server\n"
    )
    result = evaluate_stage_substance(spec, feature)
    assert not result.ok
    assert result.unsourced_requirements == ("REQ-2",)
    report = format_stage_substance_report(result)
    assert "Which requirement has no source? REQ-2" in report


def test_bdd_reject_spec_with_blank_precedent() -> None:
    spec = (
        "# Spec\n\n"
        "| ID | Requirement | Primary Source |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | Speak /v1/systemone | OmniJev README |\n\n"
        "## Precedent\n\nTBD\n"
    )
    feature = "Feature: Example\n  @live @REQ-1\n  Scenario: Live check\n    Given a live server\n"
    result = evaluate_stage_substance(spec, feature)
    assert not result.ok
    assert not result.has_precedent


def test_bdd_reject_feature_with_zero_real_system_scenarios() -> None:
    spec = (
        "# Spec\n\n"
        "| ID | Requirement | Primary Source |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | Speak /v1/systemone | OmniJev README |\n\n"
        "## Precedent\n\nChecked upstream repos.\n"
    )
    feature = (
        "Feature: Fake-only feature\n"
        "  @REQ-1\n"
        "  Scenario: Fake harness check\n"
        "    Given a fake server\n"
    )
    result = evaluate_stage_substance(spec, feature)
    assert not result.ok
    assert result.real_system_scenarios == ()
    report = format_stage_substance_report(result)
    assert "Which scenario touches the real system? none" in report


def test_bdd_red_green_replay_stack_574_fails_and_583_passes() -> None:
    # RED: stack #574 artifacts (unsourced requirements table + zero real-system scenarios)
    spec_574 = (REPO_ROOT / "docs/specs/classifier-ladder.md").read_text(encoding="utf-8")
    feature_574 = (REPO_ROOT / "docs/specs/classifier-ladder.feature").read_text(encoding="utf-8")
    res_574 = evaluate_stage_substance(spec_574, feature_574)
    assert not res_574.ok
    assert res_574.requirement_ids == ()
    assert res_574.real_system_scenarios == ()

    # GREEN: #583 artifacts (REQ-1..REQ-11 sourced, ## Precedent populated, 3 @live scenarios)
    spec_583 = (REPO_ROOT / "docs/specs/multimodal-parallel-ladder.md").read_text(encoding="utf-8")
    feature_583 = (REPO_ROOT / "docs/specs/multimodal-parallel-ladder.feature").read_text(
        encoding="utf-8"
    )
    res_583 = evaluate_stage_substance(spec_583, feature_583)
    assert res_583.ok, res_583.errors
    assert len(res_583.requirement_ids) == 11
    assert res_583.unsourced_requirements == ()
    assert res_583.unmapped_requirements == ()
    assert len(res_583.real_system_scenarios) == 3
    report_583 = format_stage_substance_report(res_583)
    assert "Which requirement has no source? none" in report_583
    assert "Classify real PR scope-hedging fixtures" in report_583
