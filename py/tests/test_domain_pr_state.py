from __future__ import annotations

from tau.contracts.pr import PRRef
from tau.domain.pr_state import Check, Record, checks, records, stack_of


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


def test_cycles_and_shared_heads_end_the_stack_without_repeats() -> None:
    assert stack_of(1, [PRRef(1, "b", "a"), PRRef(2, "a", "b")]) == [2, 1]
    assert stack_of(1, [PRRef(1, "a", "a")]) == [1]
    two_on_main = [PRRef(1, "main", "feat"), PRRef(2, "x", "main"), PRRef(3, "y", "main")]
    assert stack_of(1, two_on_main) == [1]


def test_a_pr_missing_from_the_open_list_stands_alone() -> None:
    assert stack_of(99, []) == [99]


def test_records_reads_teps_adrs_planning_records_and_provisional_ids() -> None:
    files = [
        {"path": "docs/teps/0010-grammar.md", "changeType": "MODIFIED"},
        {"path": "docs/adrs/0003-architecture.md", "changeType": "ADDED"},
        {"path": "docs/records/r-0342.1-slug.md", "changeType": "ADDED"},
        {"path": "docs/records/r-new-fix-collisions.md", "changeType": "ADDED"},
        {"path": "docs/teps/new-bookkeeping.md", "changeType": "ADDED"},
        {"path": "docs/teps/tep-0347-pr-state.md", "changeType": "MODIFIED"},
        {"path": "docs/models/0001-software-channels.md", "changeType": "MODIFIED"},
        {"path": "docs/retros/0010-agent-first-slicing-retro.md", "changeType": "ADDED"},
        {"path": "docs/specs/bus-new-api.md", "changeType": "MODIFIED"},
        {"path": "docs/INDEX.md", "changeType": "MODIFIED"},
        {"path": "docs/teps/README.md", "changeType": "MODIFIED"},
        {"path": "docs/teps/sub/0347-nested.md", "changeType": "ADDED"},
        {"path": "py/tau/domain/bookkeeping.py", "changeType": "MODIFIED"},
    ]
    assert records(files) == [
        Record("r-new-fix-collisions", "docs/records/r-new-fix-collisions.md", "added", True),
        Record("tep-new-bookkeeping", "docs/teps/new-bookkeeping.md", "added", True),
        Record("adr-0003", "docs/adrs/0003-architecture.md", "added", False),
        Record("r-0342.1", "docs/records/r-0342.1-slug.md", "added", False),
        Record("tep-0010", "docs/teps/0010-grammar.md", "modified", False),
        Record("tep-0347", "docs/teps/tep-0347-pr-state.md", "modified", False),
    ]


def test_records_handles_empty_or_malformed_file_lists() -> None:
    assert records(None) == []
    assert records(["not-a-dict", {"changeType": "ADDED"}]) == []
