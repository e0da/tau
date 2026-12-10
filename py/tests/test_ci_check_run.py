"""`ci.check_run`: post a check run as the App, and check the latest one is fresh."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tau.adapters.gh_check_run import GhCheckRuns
from tau.app.ci import check_run
from tau.contracts.ci import CheckRun
from tau.domain.ci_check_run import freshest, staleness

NOW = datetime(2026, 12, 11, 4, 0, tzinfo=UTC)
DAY = timedelta(hours=26)
MINTED = "t0k"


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


class FakeApi:
    """GitHub's REST answers for a ref whose head B merged after the nightly ran on A."""

    def __init__(self, commits: list[dict[str, object]], runs: dict[str, list[str]]) -> None:
        self.commits, self.runs_by_sha, self.asked = commits, runs, list[str]()

    def __call__(self, token: str, path: str, query: dict[str, str]) -> object:
        if path.endswith("/commits"):
            return self.commits
        sha = path.split("/")[-2]
        self.asked.append(sha)
        done = (NOW - timedelta(hours=11)).isoformat()
        return {
            "check_runs": [
                {"name": n, "status": "completed", "conclusion": "success", "completed_at": done}
                for n in self.runs_by_sha.get(sha, [])
            ]
        }


def _commit(sha: str, parent: str) -> dict[str, object]:
    return {"sha": sha, "parents": [{"sha": parent}]}


def test_a_nightly_on_the_commit_before_the_window_is_found_after_a_merge() -> None:
    api = FakeApi([_commit("B", "A")], {"A": ["nightly / check"]})
    found = GhCheckRuns(api=api).runs(
        "o/r", ref="main", name="nightly / check", token=MINTED, since=NOW - DAY
    )
    assert [r.name for r in found] == ["nightly / check"]
    assert api.asked == ["B", "A"]


def test_a_quiet_ref_asks_only_its_head() -> None:
    api = FakeApi([], {})
    GhCheckRuns(api=api).runs("o/r", ref="main", name="n", token=MINTED, since=NOW - DAY)
    assert api.asked == ["main"]


def test_commits_in_the_window_are_asked_once_each_along_first_parents() -> None:
    api = FakeApi([_commit("C", "B"), _commit("side", "A"), _commit("B", "A")], {})
    GhCheckRuns(api=api).runs("o/r", ref="main", name="n", token=MINTED, since=NOW - DAY)
    assert api.asked == ["C", "B", "A"]
