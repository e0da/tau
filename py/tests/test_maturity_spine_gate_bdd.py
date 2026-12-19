"""Stage 3 Gherkin syntax & binding check for docs/specs/maturity-and-spine-gate.feature.

Runtime step bindings are added in Stage 4 (red-green build).
"""

from __future__ import annotations

from pathlib import Path

from pytest_bdd.parser import FeatureParser

REPO_ROOT = Path(__file__).resolve().parents[2]
FEATURE_PATH = REPO_ROOT / "docs" / "specs" / "maturity-and-spine-gate.feature"


def test_maturity_and_spine_gate_feature_parses_cleanly() -> None:
    feature = FeatureParser(basedir=str(FEATURE_PATH.parent), filename=FEATURE_PATH.name).parse()
    assert feature.name == "Walking Skeleton, Component Maturity, and Spine Enforcement Gate"
    assert len(feature.scenarios) >= 18
