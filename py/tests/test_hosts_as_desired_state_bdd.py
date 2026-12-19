"""Stage 3 placeholder binding for docs/specs/hosts-as-desired-state.feature.

Full pytest-bdd step bindings are implemented in Stage 4 alongside the runtime.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FEATURE_PATH = REPO_ROOT / "docs" / "specs" / "hosts-as-desired-state.feature"


def test_hosts_as_desired_state_feature_exists() -> None:
    """Verify the Stage 3 Gherkin spec is present prior to Stage 4 step bindings."""
    content = FEATURE_PATH.read_text(encoding="utf-8")
    assert "Feature: Hosts as Desired State (TEP-8)" in content
    assert "Scenario:" in content
