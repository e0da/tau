"""`ci.check_run`: post a check run as the App, and check the latest one is fresh."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tau.app.ci import check_run
from tau.contracts.ci import CheckRun
from tau.domain.ci_check_run import freshest, staleness

NOW = datetime(2026, 12, 11, 4, 0, tzinfo=UTC)
DAY = timedelta(hours=26)


def run(*, hours_ago: float | None, status: str = "completed") -> CheckRun:
    done = None if hours_ago is None else NOW - timedelta(hours=hours_ago)
    return CheckRun(name="nightly / check", status=status, conclusion="success", completed_at=done)


def test_a_recent_completed_run_is_fresh() -> None:
    assert staleness(run(hours_ago=3), now=NOW, max_age=DAY) is None


@pytest.mark.parametrize(
    ("latest", "reason"),
    [
        (None, "no check run named 'nightly / check'"),
        (run(hours_ago=27), "completed 27.0 h ago, over the 26.0 h budget"),
        (run(hours_ago=None, status="in_progress"), "is in_progress, not completed"),
    ],
)
def test_a_missing_old_or_unfinished_run_is_stale(latest: CheckRun | None, reason: str) -> None:
    assert staleness(latest, now=NOW, max_age=DAY, name="nightly / check") == reason


def test_freshest_prefers_the_newest_finished_run_over_an_unfinished_one() -> None:
    pending, old, new = run(hours_ago=None, status="queued"), run(hours_ago=20), run(hours_ago=3)
    assert freshest([pending, old, new]) == new
    assert freshest([pending]) == pending
    assert freshest([]) is None


class FakeChecks:
    def __init__(self, *runs: CheckRun) -> None:
        self.created: list[dict[str, str]] = []
        self.runs_found = list(runs)
        self.since: datetime | None = None

    def create(self, repo: str, *, token: str, fields: dict[str, str]) -> int:
        self.created.append({"repo": repo, "token": token, **fields})
        return 0

    def runs(
        self, repo: str, *, ref: str, name: str, token: str, since: datetime
    ) -> list[CheckRun]:
        self.since = since
        return self.runs_found


def test_create_posts_a_completed_check_run_as_the_app(tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    _ = summary.write_text("all green", encoding="utf-8")
    checks = FakeChecks()
    code = check_run.create(
        repo="owner/repo",
        sha="abc",
        name="nightly / check",
        conclusion="success",
        summary_file=summary,
        ports=check_run.Ports(checks=checks, token=lambda: "t0k"),
    )
    assert code == 0
    assert checks.created == [
        {
            "repo": "owner/repo",
            "token": "t0k",
            "head_sha": "abc",
            "name": "nightly / check",
            "status": "completed",
            "conclusion": "success",
            "output[title]": "nightly / check: success",
            "output[summary]": "all green",
        }
    ]


def test_create_without_a_token_is_auth_required() -> None:
    checks = FakeChecks()
    code = check_run.create(
        repo="owner/repo",
        sha="abc",
        name="n",
        conclusion="success",
        ports=check_run.Ports(checks=checks, token=lambda: None),
    )
    assert code == check_run.AUTH_REQUIRED_EXIT
    assert checks.created == []


@pytest.mark.parametrize(
    ("found", "expected"),
    [
        ((run(hours_ago=3),), 0),
        ((run(hours_ago=30),), 1),
        ((run(hours_ago=None, status="in_progress"),), 1),
        ((), check_run.NOT_FOUND_EXIT),
    ],
)
def test_check_exits_by_freshness(found: tuple[CheckRun, ...], expected: int) -> None:
    checks = FakeChecks(*found)
    code = check_run.check(
        repo="owner/repo",
        ref="main",
        name="nightly / check",
        max_age_hours=26,
        ports=check_run.Ports(checks=checks, token=lambda: "t0k", now=lambda: NOW),
    )
    assert code == expected
    assert checks.since == NOW - DAY


def test_a_merge_since_the_nightly_does_not_make_it_stale() -> None:
    head_has_none_yet, nightly_on_an_older_commit = (), run(hours_ago=5)
    checks = FakeChecks(*head_has_none_yet, nightly_on_an_older_commit)
    code = check_run.check(
        repo="owner/repo",
        ref="main",
        name="nightly / check",
        max_age_hours=26,
        ports=check_run.Ports(checks=checks, token=lambda: "t0k", now=lambda: NOW),
    )
    assert code == 0
