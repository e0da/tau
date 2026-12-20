"""CUE vetting and loader tests for live classifier topology configs (#601)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tau.adapters.classifier.cue_loader import load_task_bundle
from tau.adapters.process.subprocess import SubprocessProcess

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "schemas/classification.cue"
EXTENDED_RISK_PATH = REPO_ROOT / "config/classifiers/pr_file_risk_extended.cue"
ROUTER_PATH = REPO_ROOT / "config/classifiers/pr_file_router.cue"


def _vet_task_bundle(bundle_path: Path) -> None:
    exported = subprocess.run(
        ["cue", "export", str(bundle_path), "--out", "json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert exported.returncode == 0, exported.stderr

    vetted = subprocess.run(
        ["cue", "vet", "-c", "-d", "#TaskBundle", str(SCHEMA_PATH), "json:", "-"],
        cwd=REPO_ROOT,
        input=exported.stdout,
        capture_output=True,
        text=True,
        check=False,
    )
    assert vetted.returncode == 0, vetted.stderr


def test_pr_file_risk_extended_cue_vets_and_loads() -> None:
    _vet_task_bundle(EXTENDED_RISK_PATH)

    tasks = load_task_bundle(
        EXTENDED_RISK_PATH,
        process=SubprocessProcess(lambda: dict(os.environ)),
        schema_path=SCHEMA_PATH,
    )
    assert [task.name for task in tasks] == [
        "touches_accounting",
        "touches_auth",
        "touches_data_migration",
        "touches_public_api",
        "missing_tests",
        "touches_core_invariants",
        "touches_external_io",
    ]
    for task in tasks:
        assert task.kind == "noul"
        assert task.noul_criteria is not None
        assert task.noul_criteria.true
        assert task.noul_criteria.false
        assert task.composition.min_confidence == 0.60


def test_pr_file_router_cue_vets_and_loads() -> None:
    _vet_task_bundle(ROUTER_PATH)

    tasks = load_task_bundle(
        ROUTER_PATH, process=SubprocessProcess(lambda: dict(os.environ)), schema_path=SCHEMA_PATH
    )
    assert len(tasks) == 1
    router = tasks[0]
    assert router.name == "file_category"
    assert router.kind == "choice"
    assert [label.name for label in router.labels] == [
        "docs",
        "tests",
        "config_schema",
        "core_code",
    ]
    assert router.composition.min_confidence == 0.60
    assert router.composition.abstain_label == "abstain"
