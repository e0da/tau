from __future__ import annotations

import json
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenario, then, when

from tau.domain.gate import ALL_CHECKS, GatePlan, plan_gate
from tau.entrypoints.cli import main

_FEATURE = str(Path(__file__).resolve().parents[2] / "docs" / "specs" / "gate-plan.feature")


@scenario(_FEATURE, "Docs-only change runs only docs:check")
def test_docs_only_change() -> None:
    pass


@scenario(_FEATURE, "Workflow-only change runs only ci:lint")
def test_workflow_only_change() -> None:
    pass


@scenario(_FEATURE, "Domain Python change runs Python checks and changed-module mutation")
def test_domain_python_change() -> None:
    pass


@scenario(_FEATURE, "Infra or unknown file widens conservatively to all core checks")
def test_infra_change_widens() -> None:
    pass


@given(parsers.parse('changed files "{files}"'), target_fixture="changed_files")
def _given_changed_files(files: str) -> list[str]:
    return [f.strip() for f in files.split(",") if f.strip()]


@when(parsers.parse('I plan the gate for tier "{tier}"'), target_fixture="gate_plan")
def _when_plan_gate(changed_files: list[str], tier: str) -> GatePlan:
    assert tier in ("T1", "T2")
    return plan_gate(changed_files, tier=tier)


@then(parsers.parse("the planned checks are {expected}"))
def _then_planned_checks(gate_plan: GatePlan, expected: str) -> None:
    want = tuple(item.strip().strip('"') for item in expected.split(","))
    assert tuple(c.name for c in gate_plan.checks) == want


@then(parsers.parse("the skipped checks include {expected}"))
def _then_skipped_checks(gate_plan: GatePlan, expected: str) -> None:
    want = {item.strip().strip('"') for item in expected.split(",")}
    skipped = {name for name, _ in gate_plan.skipped}
    assert want <= skipped


def test_every_check_is_partitioned_between_run_and_skipped() -> None:
    for sample in (
        [],
        ["README.md"],
        [".github/workflows/ci.yml"],
        ["py/tau/entrypoints/cli.py"],
        ["py/tau/domain/gate.py"],
        ["schemas/vocabulary.cue"],
        ["unknown/file.xyz"],
    ):
        result = plan_gate(sample, tier="T1")
        ran = {c.name for c in result.checks}
        skipped = {name for name, _ in result.skipped}
        assert ran.isdisjoint(skipped)
        assert ran | skipped == set(ALL_CHECKS)


def test_empty_change_skips_everything() -> None:
    result = plan_gate([], tier="T1")
    assert result.checks == ()
    assert len(result.skipped) == len(ALL_CHECKS)


def test_cli_gate_plan_json_and_text(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["gate", "plan", "--tier", "T1", "--json", "docs/INDEX.md"])
    assert exc.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tier"] == "T1"
    assert [c["name"] for c in payload["checks"]] == ["docs:check"]

    with pytest.raises(SystemExit) as exc2:
        main(["gate", "plan", "--tier", "T2", "py/tau/domain/gate.py"])
    assert exc2.value.code == 0
    text = capsys.readouterr().out
    assert "lint" in text and "mutate" in text
