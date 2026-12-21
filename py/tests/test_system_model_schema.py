"""CUE schema vet and negative conformance tests for `schemas/system_model.cue` (#648, #649)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFORMANCE_DIR = REPO_ROOT / "schemas" / "conformance" / "system_model"


def test_system_model_schema_vets_cleanly() -> None:
    proc = subprocess.run(
        ["cue", "vet", "-c", "./schemas"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    "fixture_name",
    [
        "refuse-fleet-owner-on-local-fs.cue",
        "refuse-unknown-claim-subject.cue",
        "refuse-multi-impl-behavior-without-conformance.cue",
    ],
)
def test_system_model_negative_conformance_fixtures_fail_cue_vet(fixture_name: str) -> None:
    fixture = CONFORMANCE_DIR / fixture_name
    assert fixture.is_file(), f"missing fixture: {fixture}"
    proc = subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            "schemas/policy_algebra.cue",
            "schemas/system_model_defs.cue",
            "schemas/system_model.cue",
            str(fixture.relative_to(REPO_ROOT)),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0, f"expected {fixture_name} to fail cue vet"
