from __future__ import annotations

from tau.contracts.pr import PRRef
from tau.domain.pr_state import Check, checks, stack_of


def test_a_stack_is_followed_both_ways_from_branches() -> None:
    prs = [PRRef(2, "a", "b"), PRRef(1, "main", "a"), PRRef(3, "b", "c"), PRRef(4, "main", "x")]
    assert stack_of(2, prs) == [1, 2, 3]
    assert stack_of(4, prs) == [4]


def test_a_fork_above_ends_the_stack() -> None:
    """Two PRs on one head aren't a linear stack, so neither is claimed."""
    prs = [PRRef(1, "main", "a"), PRRef(2, "a", "b"), PRRef(3, "a", "c")]
    assert stack_of(1, prs) == [1]


def test_checks_keep_the_latest_run_of_each() -> None:
    rollup = [
        {"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE", "startedAt": "1"},
        {
            "name": "ci",
            "status": "COMPLETED",
            "conclusion": "SUCCESS",
            "startedAt": "2",
            "detailsUrl": "u",
        },
        {"name": "lint", "status": "IN_PROGRESS", "startedAt": "1"},
        {"context": "legacy", "state": "ERROR"},
        {"name": "opt", "status": "COMPLETED", "conclusion": "SKIPPED"},
    ]
    assert checks(rollup) == [
        Check("ci", "pass", "u"),
        Check("legacy", "fail", ""),
        Check("lint", "pending", ""),
        Check("opt", "skipped", ""),
    ]
