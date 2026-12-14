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
_CATALOG_CASES = (
    ("write_while_planning", "inv_read_only"),
    ("overwrite_drift", "inv_guard"),
    ("skip_catalog_changes", "inv_convergence"),
    ("write_on_refusal", "inv_refusal"),
)
_MODELS = {
    "label_catalog": ("label_catalog_defects", _CATALOG_CASES),
}


def _run_quint(model: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bun",
            "run",
            "--bun",
            "quint",
            "run",
            model,
            "--verbosity=1",
            "--backend=typescript",
            "--seed=417",
            "--max-samples=500",
            "--max-steps=3",
            *arguments,
        ],
        cwd=_MODEL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


@pytest.mark.parametrize("model", _MODELS)
def test_model_invariants(model: str) -> None:
    _, cases = _MODELS[model]
    run = _run_quint(f"{model}.qnt", "--invariants", *(invariant for _, invariant in cases))
    assert run.returncode == 0, run.stdout + run.stderr


@when(parsers.parse('the "{model}" model explores "{outcome}"'), target_fixture="observed")
def explore_reconciliation(
    model: str, outcome: str
) -> tuple[str, subprocess.CompletedProcess[str]]:
    return outcome, _run_quint(f"{model}.qnt", f"--observation={outcome}")


@then("it reaches that outcome")
def check_observation(observed: tuple[str, subprocess.CompletedProcess[str]]) -> None:
    outcome, run = observed
    assert run.returncode == 0, run.stdout + run.stderr
    assert f"[observed] Observed {outcome}" in run.stdout


@pytest.mark.parametrize(
    ("module", "action", "invariant"),
    [
        pytest.param(module, action, invariant, id=action)
        for module, cases in _MODELS.values()
        for action, invariant in cases
    ],
)
def test_model_rejects_seeded_defect(module: str, action: str, invariant: str) -> None:
    run = _run_quint(f"{module}.qnt", f"--step={action}", f"--invariant={invariant}")
    assert run.returncode != 0
    assert "[violation]" in run.stdout + run.stderr, run.stdout + run.stderr


def _validate_fixture(fixture: Path, definition: str) -> None:
    validation = subprocess.run(
        ["cue", "vet", "schemas/issue-labels.cue", str(fixture), "-d", definition],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert validation.returncode == 0, validation.stdout + validation.stderr


def _check_witness(tmp_path: Path, model: str, observation: str, filename: str) -> Path:
    trace = json.loads((_MODEL / "traces" / filename).read_text())
    generated = tmp_path / filename
    run = _run_quint(model, f"--observation={observation}", f"--out-itf={generated}")
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads(generated.read_text())["states"] == trace["states"]

    return generated


class _CatalogState(TypedDict):
    live: dict[str, list[dict[str, str]]]


class _CatalogTrace(TypedDict):
    states: list[_CatalogState]


def test_catalog_fixture_matches_model_witness_and_schema(tmp_path: Path) -> None:
    fixture = _ROOT / "schemas/conformance/issue-labels/apply-catalog.json"
    _validate_fixture(fixture, "#LabelCatalogFixture")
    witness = _check_witness(
        tmp_path, "label_catalog.qnt", "catalog_converges", "catalog-converges.itf.json"
    )
    states = cast("_CatalogTrace", json.loads(witness.read_text()))["states"]
    assert json.loads(fixture.read_text()) == {
        "observed": sorted(states[0]["live"]["#set"], key=lambda label: label["name"]),
        "expected": sorted(states[-1]["live"]["#set"], key=lambda label: label["name"]),
    }
