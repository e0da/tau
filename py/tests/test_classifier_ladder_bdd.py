"""Stage 3 BDD feature binding placeholder for docs/specs/classifier-ladder.feature.

Executable pytest-bdd step definitions are added in Stage 4 alongside the
runtime implementation. This module ensures the Stage 3 Gherkin spec is
registered and verified non-empty before implementation begins.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FEATURE_FILE = REPO_ROOT / "docs" / "specs" / "classifier-ladder.feature"


def test_classifier_ladder_feature_spec_exists() -> None:
    text = FEATURE_FILE.read_text(encoding="utf-8")
    assert FEATURE_FILE.name == "classifier-ladder.feature"
    assert "Feature: Declarative Classifier and Self-Review Classifier Ladder" in text
    assert text.count("Scenario:") == 12
