"""Placeholder BDD binding for docs/specs/ci-run.feature (Stage 2/3 spec gate).

Full pytest-bdd step bindings are added in Stage 4 alongside the implementation.
"""

from __future__ import annotations

from pathlib import Path

FEATURE_FILE = Path(__file__).resolve().parents[2] / "docs" / "specs" / "ci-run.feature"


def test_ci_run_feature_exists() -> None:
    assert FEATURE_FILE.is_file()
