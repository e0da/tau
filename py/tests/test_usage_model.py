from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.contracts.usage import Harness, Reading
from tau.domain.usage import project

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
RESET = NOW + timedelta(hours=1)


def test_projection_uses_same_cycle_and_trailing_hour() -> None:
    readings = (
        Reading(Harness.CLAUDE, "five_hour", NOW, RESET, 70),
        Reading(Harness.CLAUDE, "five_hour", NOW - timedelta(minutes=30), RESET, 50),
        Reading(Harness.CLAUDE, "five_hour", NOW - timedelta(hours=2), RESET, 0),
        Reading(Harness.CLAUDE, "five_hour", NOW - timedelta(hours=1), NOW, 92),
        Reading(Harness.CODEX, "five_hour", NOW, RESET, 20),
    )
    claude, codex = project(readings, NOW + timedelta(minutes=15))
    assert claude.reading.used_percent == 70
    assert claude.burn_percent_per_hour == 40
    assert claude.projected_percent_at_reset == 110
    assert claude.hours_to_exhaustion == pytest.approx(0.5)
    assert codex.burn_percent_per_hour is None
    assert codex.projected_percent_at_reset is None
    assert codex.hours_to_exhaustion is None
    assert project(readings, RESET) == ()


def test_zero_burn_and_exhausted_window() -> None:
    earlier = NOW - timedelta(hours=1)
    readings = (
        Reading(Harness.CLAUDE, "weekly", earlier, RESET, 30),
        Reading(Harness.CLAUDE, "weekly", NOW, RESET, 20),
        Reading(Harness.CODEX, "primary", NOW, RESET, 100),
        Reading(Harness.CODEX, "secondary", earlier, RESET, 90),
        Reading(Harness.CODEX, "secondary", NOW, RESET, 100),
        Reading(Harness.GEMINI, "pro", earlier, RESET, 50),
        Reading(Harness.GEMINI, "pro", NOW, RESET, 75),
    )
    claude, codex_primary, codex_secondary, gemini = project(readings, NOW)
    assert claude.burn_percent_per_hour == 0
    assert claude.projected_percent_at_reset == 20
    assert claude.hours_to_exhaustion is None
    assert codex_primary.hours_to_exhaustion == 0
    assert codex_secondary.hours_to_exhaustion == 0
    assert gemini.projected_percent_at_reset == 100
    assert gemini.hours_to_exhaustion == pytest.approx(1.0)


def test_exact_crossing_with_non_integer_hour_interval() -> None:
    readings = (
        Reading(
            Harness.CLAUDE,
            "five_hour",
            NOW - timedelta(minutes=13),
            NOW + timedelta(minutes=1287),
            0,
        ),
        Reading(Harness.CLAUDE, "five_hour", NOW, NOW + timedelta(minutes=1287), 1),
    )
    (result,) = project(readings, NOW)
    assert result.hours_to_exhaustion == pytest.approx(21.45)

    just_after_reset = (
        Reading(
            Harness.CLAUDE,
            "five_hour",
            NOW - timedelta(seconds=1),
            NOW + timedelta(seconds=49),
            0,
        ),
        Reading(Harness.CLAUDE, "five_hour", NOW, NOW + timedelta(seconds=49), 1.999999991),
    )
    (after,) = project(just_after_reset, NOW)
    assert after.hours_to_exhaustion is None


@given(st.integers(min_value=0, max_value=99), st.integers(min_value=0, max_value=99))
def test_exhaustion_requires_projected_usage_to_reach_limit(first: int, last: int) -> None:
    readings = (
        Reading(Harness.GEMINI, "pro", NOW - timedelta(hours=1), RESET, first),
        Reading(Harness.GEMINI, "pro", NOW, RESET, last),
    )
    (result,) = project(readings, NOW)
    assert result.burn_percent_per_hour == max(0, last - first)
    expected = last + max(0, last - first)
    assert result.projected_percent_at_reset == expected
    assert (result.hours_to_exhaustion is not None) == (expected >= 100)
