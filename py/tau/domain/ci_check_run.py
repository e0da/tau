"""A GitHub check run's freshness: the nightly-check staleness rule."""

from __future__ import annotations

from datetime import datetime, timedelta

from tau.contracts.ci import CheckRun


def staleness(
    latest: CheckRun | None, *, now: datetime, max_age: timedelta, name: str = ""
) -> str | None:
    """Return why the latest check run is stale, or None when it completed within `max_age`."""
    if latest is None:
        return f"no check run named {name!r}"
    if latest.status != "completed" or latest.completed_at is None:
        return f"is {latest.status}, not completed"
    age = now - latest.completed_at
    if age > max_age:
        hours, budget = age / timedelta(hours=1), max_age / timedelta(hours=1)
        return f"completed {hours:.1f} h ago, over the {budget:.1f} h budget"
    return None
