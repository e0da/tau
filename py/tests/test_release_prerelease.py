"""Unit and Hypothesis property tests for pre-release -rc.N SemVer support."""

from __future__ import annotations

import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.domain.release import (
    CommitEntry,
    SemVer,
    check_tag_monotonic,
    compute_release_plan,
    is_prerelease_tag,
    latest_tag,
    parse_release_tag,
)


def test_parse_release_tag_rc_and_stable() -> None:
    assert parse_release_tag("tau/v0.1.0") == ("tau", SemVer(0, 1, 0))
    assert parse_release_tag("tau/v0.1.0-rc.1") == ("tau", SemVer(0, 1, 0, rc=1))
    assert parse_release_tag("tau/v1.2.3-rc.42") == ("tau", SemVer(1, 2, 3, rc=42))
    assert SemVer(0, 1, 0, rc=2).format() == "v0.1.0-rc.2"
    assert SemVer(0, 1, 0).format() == "v0.1.0"


def test_is_prerelease_tag() -> None:
    assert is_prerelease_tag("tau/v0.1.0-rc.1") is True
    assert is_prerelease_tag("tau/v1.0.0-rc.10") is True
    assert is_prerelease_tag("tau/v0.1.0") is False
    with pytest.raises(ValueError, match="Invalid release tag"):
        is_prerelease_tag("tau/v0.1.0-alpha.1")


@pytest.mark.parametrize(
    "bad_tag",
    [
        "tau/v0.1.0-rc.0",
        "tau/v0.1.0-rc.01",
        "tau/v0.1.0-alpha.1",
        "tau/v0.1.0-rc.",
        "tau/v0.1.0-rc.-1",
        "tau/v0.1.0-rc.1\n",
        " tau/v0.1.0-rc.1",
        "tau/v0.1.0-rc.1 ",
        "tau/v0.1.0-rc.1\x00",
        "tau/v0.1.0-rc.1+build.1",
    ],
)
def test_invalid_rc_tags_rejected(bad_tag: str) -> None:
    with pytest.raises(ValueError, match="Invalid release tag"):
        parse_release_tag(bad_tag)


def test_semver_2_0_precedence_chain() -> None:
    chain = [
        SemVer.parse("v0.1.0-rc.1"),
        SemVer.parse("v0.1.0-rc.2"),
        SemVer.parse("v0.1.0"),
        SemVer.parse("v0.1.1-rc.1"),
        SemVer.parse("v0.1.1"),
    ]
    for earlier, later in itertools.pairwise(chain):
        assert earlier < later
        assert later > earlier
        assert earlier != later
    assert SemVer(0, 1, 0).__lt__("not-a-semver") is NotImplemented


def test_plan_promotes_past_rc_to_stable() -> None:
    plan = compute_release_plan(
        "tau",
        tags=["tau/v0.1.0-rc.1", "tau/v0.1.0-rc.2"],
        commits=[CommitEntry("fix", "release", "polish rc", False)],
    )
    assert plan.current_version == SemVer(0, 1, 0, rc=2)
    assert plan.next_version == SemVer(0, 1, 0)
    assert plan.tag == "tau/v0.1.0"
    assert plan.bump == "promote"


def test_monotonic_progression_across_rc_and_stable() -> None:
    assert check_tag_monotonic("tau/v0.1.0-rc.2", ["tau/v0.1.0-rc.1"]) == (
        "tau",
        SemVer(0, 1, 0, rc=2),
    )
    assert check_tag_monotonic("tau/v0.1.0", ["tau/v0.1.0-rc.1", "tau/v0.1.0-rc.2"]) == (
        "tau",
        SemVer(0, 1, 0),
    )
    assert check_tag_monotonic("tau/v0.1.1-rc.1", ["tau/v0.1.0"]) == (
        "tau",
        SemVer(0, 1, 1, rc=1),
    )
    with pytest.raises(ValueError, match="not strictly greater"):
        check_tag_monotonic("tau/v0.1.0-rc.1", ["tau/v0.1.0-rc.2"])
    with pytest.raises(ValueError, match="not strictly greater"):
        check_tag_monotonic("tau/v0.1.0-rc.3", ["tau/v0.1.0"])


def test_latest_tag_respects_semver_precedence() -> None:
    assert latest_tag(
        ["tau/v0.1.0-rc.1", "tau/v0.1.0", "tau/v0.1.0-rc.2"],
        "tau",
        exclude=None,
    ) == ("tau/v0.1.0", SemVer(0, 1, 0))
    assert latest_tag(
        ["tau/v0.1.0-rc.1", "tau/v0.1.0-rc.10", "tau/v0.1.0-rc.2"],
        "tau",
        exclude=None,
    ) == ("tau/v0.1.0-rc.10", SemVer(0, 1, 0, rc=10))


@given(
    major=st.integers(min_value=0, max_value=50),
    minor=st.integers(min_value=0, max_value=50),
    patch=st.integers(min_value=0, max_value=50),
    rc1=st.integers(min_value=1, max_value=50),
    rc2=st.integers(min_value=1, max_value=50),
)
def test_pbt_rc_roundtrip_and_precedence(
    major: int, minor: int, patch: int, rc1: int, rc2: int
) -> None:
    v_rc1 = SemVer(major, minor, patch, rc=rc1)
    v_rc2 = SemVer(major, minor, patch, rc=rc2)
    v_stable = SemVer(major, minor, patch)

    assert parse_release_tag(f"tau/{v_rc1.format()}") == ("tau", v_rc1)
    assert is_prerelease_tag(f"tau/{v_rc1.format()}") is True
    assert is_prerelease_tag(f"tau/{v_stable.format()}") is False
    assert v_rc1 < v_stable
    assert v_rc2 < v_stable
    if rc1 < rc2:
        assert v_rc1 < v_rc2
    elif rc1 > rc2:
        assert v_rc1 > v_rc2
    else:
        assert v_rc1 == v_rc2


def test_compute_release_plan_for_existing_rc_tag_in_history() -> None:
    """release:build calls plan(..., for_tag=tag) after the RC tag already exists."""
    plan = compute_release_plan(
        "tau",
        tags=["tau/v0.1.0-rc.1"],
        commits=[
            CommitEntry(
                commit_type="feat",
                scope="release",
                summary="add rolling draft",
                breaking=False,
            )
        ],
        for_tag="tau/v0.1.0-rc.1",
    )
    assert plan.tag == "tau/v0.1.0-rc.1"
    assert plan.current_version is None


def test_compute_release_plan_bumps_normally_after_stable_with_older_rc_tags() -> None:
    """Once stable tau/v0.1.0 exists, older -rc tags never confuse next SemVer bump."""
    plan = compute_release_plan(
        "tau",
        tags=["tau/v0.1.0-rc.1", "tau/v0.1.0-rc.2", "tau/v0.1.0"],
        commits=[
            CommitEntry(
                commit_type="fix",
                scope="cli",
                summary="tighten flag parsing",
                breaking=False,
            )
        ],
    )
    assert plan.current_version == SemVer(0, 1, 0)
    assert plan.tag == "tau/v0.1.1"
    assert plan.bump == "patch"
