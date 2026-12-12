"""Verify the issue-label reconciliation model and its seeded defects."""

import json
import subprocess
from pathlib import Path
from typing import TypedDict, cast

import pytest
from pytest_bdd import parsers, scenarios, then, when

_ROOT = Path(__file__).resolve().parents[2]
_MODEL = _ROOT / "docs" / "models" / "issue-labels"
scenarios(str(_ROOT / "docs/specs/issue-labels.feature"))
_CASES = (
    ("bypass_authority", "inv_authority"),
    ("guess_kind", "inv_triage"),
    ("omit_label", "inv_projection"),
    ("discard_workflow_label", "inv_preservation"),
    ("unstable_disposition", "inv_idempotence"),
)


def _run_quint(model: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "quint",
            "run",
            model,
            "--verbosity=1",
            "--backend=typescript",
            "--seed=417",
            "--max-samples=500",
            "--max-steps=2",
            *arguments,
        ],
        cwd=_MODEL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_model_invariants() -> None:
    run = _run_quint("issue_labels.qnt", "--invariants", *(invariant for _, invariant in _CASES))
    assert run.returncode == 0, run.stdout + run.stderr


@when(parsers.parse('the model explores reconciliation for "{outcome}"'), target_fixture="observed")
def explore_reconciliation(outcome: str) -> tuple[str, subprocess.CompletedProcess[str]]:
    return outcome, _run_quint("issue_labels.qnt", f"--observation={outcome}")


@then("it reaches that outcome")
def check_observation(observed: tuple[str, subprocess.CompletedProcess[str]]) -> None:
    outcome, run = observed
    assert run.returncode == 0, run.stdout + run.stderr
    assert f"[observed] Observed {outcome}" in run.stdout


@pytest.mark.parametrize(("action", "invariant"), _CASES, ids=[action for action, _ in _CASES])
def test_model_rejects_seeded_defect(action: str, invariant: str) -> None:
    run = _run_quint("issue_label_defects.qnt", f"--step={action}", f"--invariant={invariant}")
    assert run.returncode != 0
    assert "[violation]" in run.stdout + run.stderr, run.stdout + run.stderr


class _ItfSet(TypedDict):
    catalog: dict[str, list[str]]
    labels: dict[str, list[str]]


class _ItfInput(_ItfSet):
    authorized: bool
    kind: str


class _ItfResult(_ItfSet):
    disposition: str


class _ItfState(TypedDict):
    input: _ItfInput
    result: _ItfResult


class _ItfTrace(TypedDict):
    states: list[_ItfState]


def test_shared_fixture_matches_model_witness_and_schema(tmp_path: Path) -> None:
    fixture = _ROOT / "schemas/conformance/issue-labels/repair-tep.json"
    validation = subprocess.run(
        ["cue", "vet", "schemas/issue-labels.cue", str(fixture), "-d", "#IssueLabelFixture"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert validation.returncode == 0, validation.stdout + validation.stderr

    trace = cast("_ItfTrace", json.loads((_MODEL / "traces/repaired-tep.itf.json").read_text()))
    generated = tmp_path / "repaired-tep.itf.json"
    run = _run_quint("issue_labels.qnt", "--observation=repaired_tep", f"--out-itf={generated}")
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads(generated.read_text())["states"] == trace["states"]

    initial = trace["states"][0]["input"]
    repaired = trace["states"][-1]["result"]
    assert json.loads(fixture.read_text()) == {
        "input": {
            "authorized": initial["authorized"],
            "kind": initial["kind"],
            "catalog": sorted(initial["catalog"]["#set"]),
            "labels": sorted(initial["labels"]["#set"]),
        },
        "expected": {
            "catalog": sorted(repaired["catalog"]["#set"]),
            "labels": sorted(repaired["labels"]["#set"]),
            "disposition": repaired["disposition"],
        },
    }
