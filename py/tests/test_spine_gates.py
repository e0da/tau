"""Red-Green BDD tests for #550 Gates (a)-(d) and #551 Part 4 hook bridge."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tau.composition import actions
from tau.domain.spine_gate import (
    DEFAULT_GATE_C_MODE,
    DraftUnit,
    GateBInput,
    OutboundKind,
    evaluate_gate_a_create,
    evaluate_gate_a_ready,
    evaluate_gate_b,
    evaluate_gate_c,
    evaluate_gate_d,
    evaluate_stage_substance,
    extract_spine_links,
    format_stage_substance_report,
    spec_has_populated_precedent,
    spec_has_precedent_section,
)


def test_gate_a_allows_adding_pr_to_existing_draft_stack_unit() -> None:
    units = (DraftUnit(unit_id=1, agent="agent_a", pr_numbers=(101,)),)
    assert evaluate_gate_a_create("agent_a", unit_id=1, open_draft_units=units) is None


def test_gate_a_blocks_creating_second_unrelated_draft_unit() -> None:
    units = (DraftUnit(unit_id=1, agent="agent_a", pr_numbers=(101,)),)
    err = evaluate_gate_a_create("agent_a", unit_id=2, open_draft_units=units)
    assert err is not None
    assert "unit" in err.lower()


def test_gate_a_drains_pileup_via_oldest_unit_without_deadlock() -> None:
    units = (
        DraftUnit(unit_id=1, agent="agent_a", pr_numbers=(101,)),
        DraftUnit(unit_id=2, agent="agent_a", pr_numbers=(102,)),
    )
    assert evaluate_gate_a_ready("agent_a", unit_id=1, open_draft_units=units) is None
    err = evaluate_gate_a_ready("agent_a", unit_id=2, open_draft_units=units)
    assert err is not None
    assert "oldest" in err.lower()


def test_gate_b_allows_runtime_pr_with_model_spec_precedent_and_completeness() -> None:
    inp = GateBInput(
        is_runtime_code=True,
        touches_stateful_subsystem=True,
        linked_model_paths=("docs/models/0011-maturity-and-spine-gate.md",),
        linked_spec_paths=("docs/specs/maturity-and-spine-gate.md",),
        spec_has_precedent=True,
        completeness_ok=True,
    )
    assert evaluate_gate_b(inp) == []


def test_gate_b_blocks_runtime_pr_when_spec_lacks_precedent() -> None:
    inp = GateBInput(
        is_runtime_code=True,
        touches_stateful_subsystem=False,
        linked_model_paths=("docs/models/0011-maturity-and-spine-gate.md",),
        linked_spec_paths=("docs/specs/maturity-and-spine-gate.md",),
        spec_has_precedent=False,
        completeness_ok=True,
    )
    errors = evaluate_gate_b(inp)
    assert any("Precedent" in err for err in errors)


def test_gate_b_blocks_runtime_pr_without_model_or_spec() -> None:
    inp = GateBInput(
        is_runtime_code=True,
        touches_stateful_subsystem=False,
        linked_model_paths=(),
        linked_spec_paths=(),
        spec_has_precedent=False,
        completeness_ok=True,
    )
    errors = evaluate_gate_b(inp)
    assert any("model" in err.lower() for err in errors)
    assert any("spec" in err.lower() for err in errors)


def test_gate_b_refuses_level1_exemption_for_stateful_subsystem() -> None:
    inp = GateBInput(
        is_runtime_code=True,
        touches_stateful_subsystem=True,
        linked_model_paths=(),
        linked_spec_paths=(),
        spec_has_precedent=False,
        completeness_ok=True,
        level1_exemption_reason="stateless helper",
        has_property_test=True,
    )
    errors = evaluate_gate_b(inp)
    assert any("stateful" in err.lower() for err in errors)


def test_gate_b_allows_level1_exemption_for_stateless_change_with_property_test() -> None:
    inp = GateBInput(
        is_runtime_code=True,
        touches_stateful_subsystem=False,
        linked_model_paths=(),
        linked_spec_paths=(),
        spec_has_precedent=False,
        completeness_ok=True,
        level1_exemption_reason="pure parser helper",
        has_property_test=True,
    )
    assert evaluate_gate_b(inp) == []


def test_gate_b_extract_links_and_precedent_heading() -> None:
    body = "Model: docs/models/0011-maturity-and-spine-gate.md\nSpec: docs/specs/foo.md\n"
    models, specs = extract_spine_links(body)
    assert models == ("docs/models/0011-maturity-and-spine-gate.md",)
    assert specs == ("docs/specs/foo.md",)
    assert spec_has_precedent_section("# Spec\n\n## Precedent\n\nTable here.\n")
    assert not spec_has_precedent_section("# Spec\n\n## Architecture\n\nNo precedent.\n")


def test_gate_c_defaults_to_advisory_and_warns_without_blocking() -> None:
    assert DEFAULT_GATE_C_MODE == "advisory"
    body = "This is stubbed and those references go in a follow-up PR."
    advisory = evaluate_gate_c(body)
    assert advisory.matches
    assert advisory.mode == "advisory"
    assert not advisory.blocked
    assert advisory.warning is not None

    enforced = evaluate_gate_c(body, mode="enforce")
    assert enforced.matches
    assert enforced.blocked
    assert enforced.warning is not None


def test_gate_c_allows_attributed_maintainer_quote() -> None:
    body = '> Maintainer deferred (#551): "keep this in a follow-up PR for now"\n'
    result = evaluate_gate_c(body, mode="enforce")
    assert result.matches == ()
    assert not result.blocked


def test_gate_c_ignores_fenced_and_inline_code_spans() -> None:
    body = (
        "Mentioning `for now` in inline code is fine.\n\n"
        "```markdown\n"
        "Do not write follow-up PR in prose.\n"
        "```\n"
    )
    result = evaluate_gate_c(body, mode="enforce")
    assert result.matches == ()
    assert not result.blocked


def test_gate_c_avoids_false_positives_on_roadmap_and_threat_model() -> None:
    body = (
        "This validates Phase 5 platform primitives.\n"
        "Security boundary: Collusion between key-holders is out of scope.\n"
    )
    result = evaluate_gate_c(body, mode="enforce")
    assert result.matches == ()
    assert not result.blocked


@pytest.mark.parametrize("kind", ["issue", "pr", "comment", "commit", "push"])
def test_gate_d_blocks_public_outbound_matching_overlay_denylist(kind: OutboundKind) -> None:
    err = evaluate_gate_d(
        kind=kind,
        target_public=True,
        text="Attempting to post private-overlay-secret-token to public repo",
        deny_patterns=("private-overlay-secret-token",),
    )
    assert err is not None
    assert "deny-list" in err.lower()
    assert "private-overlay-secret-token" not in err


def test_gate_d_fails_closed_when_denylist_unreadable() -> None:
    err = evaluate_gate_d(
        kind="pr",
        target_public=True,
        text="harmless body",
        deny_patterns=(),
        deny_list_error="overlay deny-list file unreadable",
    )
    assert err is not None
    assert "fail-closed" in err.lower()


def test_gate_d_allows_non_public_outbound() -> None:
    err = evaluate_gate_d(
        kind="comment",
        target_public=False,
        text="private-overlay-secret-token",
        deny_patterns=("private-overlay-secret-token",),
    )
    assert err is None


def test_harness_hook_outbound_deny_blocks_public_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deny_file = tmp_path / "deny.txt"
    deny_file.write_text("secret-overlay-marker\n", encoding="utf-8")
    monkeypatch.setenv("TAU_OUTBOUND_DENY_LIST", str(deny_file))
    cmd = "gh issue comment 551 --repo e0da/tau --body 'leaks secret-overlay-marker'"
    payload = json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(tmp_path)}
    )
    res = actions.harness_hook_check("outbound-deny", payload)
    assert res.exit_code == 1
    assert "deny-list" in res.stderr.lower()


def test_harness_hook_session_start_fails_open_on_missing_manifest(tmp_path: Path) -> None:
    payload = json.dumps({"cwd": str(tmp_path)})
    res = actions.harness_hook_check("session-start", payload)
    assert res.exit_code == 0
    assert "warning" in res.stderr.lower() or "maturity" in res.stderr.lower()


def test_stage_substance_detects_unmapped_requirements() -> None:
    spec = (
        "# Spec\n\n"
        "| ID | Requirement | Primary Source |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | First | Issue #583 |\n"
        "| REQ-2 | Second | Issue #584 |\n\n"
        "## Precedent\n\nChecked upstream.\n"
    )
    feature = (
        "Feature: Partial coverage\n"
        "  @real-system @REQ-1\n"
        "  Scenario: Covers only REQ-1\n"
        "    Given real system\n"
    )
    result = evaluate_stage_substance(spec, feature)
    assert not result.ok
    assert result.unmapped_requirements == ("REQ-2",)
    assert result.real_system_scenarios == ("Covers only REQ-1",)


def test_stage_substance_cli_json_and_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from tau.entrypoints.cli import main

    spec = tmp_path / "spec.md"
    feature = tmp_path / "feat.feature"
    spec.write_text(
        "# Spec\n\n"
        "| ID | Requirement | Source |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | Real check | #584 |\n\n"
        "## Precedent\n\nChecked repos.\n",
        encoding="utf-8",
    )
    feature.write_text(
        "Feature: Check\n  @live @REQ-1\n  Scenario: Live run\n    Given live\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as exc:
        main(["spine", "check", "--spec", str(spec), "--feature", str(feature), "--json"])
    assert exc.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["unsourced_requirements"] == []
    assert payload["real_system_scenarios"] == ["Live run"]

    report = format_stage_substance_report(
        evaluate_stage_substance(
            spec.read_text(encoding="utf-8"), feature.read_text(encoding="utf-8")
        )
    )
    assert "Which requirement has no source? none" in report
    assert "Which scenario touches the real system? Live run" in report

    # Plain-text stdout on passing check (exit 0)
    with pytest.raises(SystemExit) as exc:
        main(["spine", "check", "--spec", str(spec), "--feature", str(feature)])
    assert exc.value.code == 0
    plain_pass = capsys.readouterr().out
    assert "Which requirement has no source? none" in plain_pass
    assert "Stage substance check PASSED" in plain_pass

    # Failed check (exit 1)
    bad_feature = tmp_path / "bad.feature"
    bad_feature.write_text(
        "Feature: Mocked\n  @REQ-1\n  Scenario: Unit only\n    Given mock\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as exc:
        main(["spine", "check", "--spec", str(spec), "--feature", str(bad_feature)])
    assert exc.value.code == 1
    plain_fail = capsys.readouterr().out
    assert "Stage substance check FAILED" in plain_fail
    assert "Which scenario touches the real system? none" in plain_fail

    # Missing spec / feature files (exit 2)
    with pytest.raises(SystemExit) as exc:
        main(["spine", "check", "--spec", str(tmp_path / "missing.md"), "--feature", str(feature)])
    assert exc.value.code == 2
    assert "--spec not found" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        main(
            ["spine", "check", "--spec", str(spec), "--feature", str(tmp_path / "missing.feature")]
        )
    assert exc.value.code == 2
    assert "--feature not found" in capsys.readouterr().err


def test_stage_substance_ignores_tables_without_source_column() -> None:
    feature = "Feature: F\n  @live @REQ-1\n  Scenario: S\n    Given x\n"

    # No-source-col table must NOT fabricate sources (false-pass)
    spec_no_source = (
        "# Spec\n\n"
        "| ID | Requirement | Owner |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | Do thing | Alice |\n\n"
        "## Precedent\n\nChecked upstream.\n"
    )
    res_no_source = evaluate_stage_substance(spec_no_source, feature)
    assert not res_no_source.ok
    assert res_no_source.requirement_ids == ()

    # 2-col mapping table after sourced table must NOT poison unsourced_requirements (false-fail)
    spec_with_mapping = (
        "# Spec\n\n"
        "| ID | Requirement | Source |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | Do thing | Issue #583 |\n\n"
        "| Requirement | Scenario |\n"
        "| --- | --- |\n"
        "| REQ-1 | S |\n\n"
        "## Precedent\n\nChecked upstream.\n"
    )
    res_with_mapping = evaluate_stage_substance(spec_with_mapping, feature)
    assert res_with_mapping.ok
    assert res_with_mapping.unsourced_requirements == ()


@pytest.mark.parametrize(
    "spec_text",
    [
        "# Spec\n\n## Precedent & Prior Art\n\nTBD\n",
        "# Spec\n\n## Precedent\n\n<!-- TODO: fill in -->\n",
        "# Spec\n\n## Precedent\n\n| Project | Lesson |\n",
        "# Spec\n\n## Precedent\n\n| Project | Lesson |\n| --- | --- |\n| TBD | - |\n",
        "# Spec\n\n## Precedent\n\n- TBD\n* none\n+ N/A\n> TODO\n1. unknown\n",
    ],
)
def test_spec_has_populated_precedent_rejects_placeholders(spec_text: str) -> None:
    assert not spec_has_populated_precedent(spec_text)


def test_stage_substance_handles_escaped_pipes_before_tbd_source() -> None:
    spec = (
        "# Spec\n\n"
        "| ID | Requirement | Primary Source |\n"
        "| --- | --- | --- |\n"
        r'| REQ-1 | Support "noul" \| "choice" | TBD |'
        "\n\n"
        "## Precedent\n\nChecked upstream.\n"
    )
    feature = "Feature: F\n  @live @REQ-1\n  Scenario: S\n    Given x\n"
    result = evaluate_stage_substance(spec, feature)
    assert not result.ok
    assert result.unsourced_requirements == ("REQ-1",)


def test_stage_substance_ignores_inline_comment_tags_and_examples_tag_leak() -> None:
    spec = (
        "# Spec\n\n"
        "| ID | Requirement | Source |\n"
        "| --- | --- | --- |\n"
        "| REQ-1 | First | #583 |\n\n"
        "## Precedent\n\nChecked upstream.\n"
    )
    feature = (
        "Feature: Tag hygiene\n"
        "  @REQ-1 # @live\n"
        "  Scenario Outline: Commented live tag\n"
        "    Given <x>\n"
        "    @live\n"
        "    Examples:\n"
        "      | x |\n"
        "      | 1 |\n"
        "  Scenario: Next scenario should not inherit Examples tag\n"
        "    Given y\n"
    )
    result = evaluate_stage_substance(spec, feature)
    assert not result.ok
    assert result.real_system_scenarios == ()
