"""Behavioral and property-based tests for tau_gov.domain.release."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tau_gov.domain.release import (
    CommitEntry,
    SemVer,
    compute_next_version,
    parse_commit,
    render_release_notes,
)


def test_semver_parse_and_format() -> None:
    assert SemVer.parse("v1.2.3") == SemVer(1, 2, 3)
    assert SemVer.parse("0.1.0").format() == "v0.1.0"
    with pytest.raises(ValueError, match="Invalid SemVer"):
        SemVer.parse("not-a-version")


def test_parse_commit_variants() -> None:
    feat = parse_commit("feat(tau-core): add channels")
    assert feat == CommitEntry("feat", "tau-core", "add channels", False)
    breaking_bang = parse_commit("feat(tau-core)!: drop legacy")
    assert breaking_bang is not None and breaking_bang.breaking is True
    breaking_footer = parse_commit("fix(tau-core): tweak", "BREAKING CHANGE: signature")
    assert breaking_footer is not None and breaking_footer.breaking is True
    assert parse_commit("random non-conventional message") is None


@given(
    major=st.integers(min_value=0, max_value=20),
    minor=st.integers(min_value=0, max_value=20),
    patch=st.integers(min_value=0, max_value=20),
)
def test_compute_next_version_monotonic(major: int, minor: int, patch: int) -> None:
    cur = SemVer(major, minor, patch)
    v_init, bump_init = compute_next_version(None, [])
    assert (v_init, bump_init) == (SemVer(0, 1, 0), "initial")

    v_patch, b_patch = compute_next_version(cur, [CommitEntry("fix", None, "bug", False)])
    assert b_patch == "patch" and v_patch > cur

    v_minor, b_minor = compute_next_version(cur, [CommitEntry("feat", None, "new", False)])
    assert b_minor == "minor" and v_minor > v_patch

    v_major, b_major = compute_next_version(cur, [CommitEntry("feat", None, "brk", True)])
    assert b_major == "major" and v_major > v_minor


def test_render_release_notes_rollups() -> None:
    c1 = CommitEntry("fix", "tau-gov", "fix bug", False)
    c2 = CommitEntry("feat", "tau-gov", "new feature", True)
    notes = render_release_notes("tau-gov", SemVer(2, 0, 0), "major", [c1], [c1, c2], [c2])
    assert "# tau-gov v2.0.0 (major)" in notes
    assert "## Rollup since last minor" in notes
    assert "## Rollup since last major" in notes
    assert "**feat!:** new feature" in notes
    empty = render_release_notes("tau-gov", SemVer(0, 1, 0), "initial", [])
    assert "No conventional commits recorded." in empty
