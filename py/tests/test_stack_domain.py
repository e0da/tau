from __future__ import annotations

import pytest

from tau.contracts.pr import PRRef
from tau.contracts.stack import SingleStackViolation, StackBranch, StackPreconditionError
from tau.domain.stack import (
    active_stack_top,
    check_single_stack,
    plan_after_merge,
    plan_onto,
    select_merge_point,
)


def test_active_stack_top_walks_chain() -> None:
    prs = (
        PRRef(number=10, base="main", head="feat/a"),
        PRRef(number=11, base="feat/a", head="feat/b"),
        PRRef(number=12, base="feat/b", head="feat/c"),
    )
    assert active_stack_top(prs) == "feat/c"
    assert active_stack_top(()) is None


def test_check_single_stack_allows_when_no_open_main_pr() -> None:
    check_single_stack((), target_base="main")
    check_single_stack((), target_base="")


def test_check_single_stack_refuses_parallel_main_pr_and_names_top() -> None:
    prs = (
        PRRef(number=10, base="main", head="feat/a"),
        PRRef(number=11, base="feat/a", head="feat/b"),
    )
    with pytest.raises(SingleStackViolation) as exc_info:
        check_single_stack(prs, target_base="main")
    assert exc_info.value.active_top == "feat/b"
    assert exc_info.value.open_main_prs == (10,)
    assert "tau stack onto feat/b" in str(exc_info.value)


def test_check_single_stack_allows_stacked_pr_or_explicit_reason() -> None:
    prs = (PRRef(number=10, base="main", head="feat/a"),)
    check_single_stack(prs, target_base="feat/a")
    check_single_stack(prs, target_base="main", allow_parallel_reason="urgent hotfix")


def test_select_merge_point_stops_at_unapproved_middle_pr() -> None:
    branches = (
        StackBranch(name="feat/a", base="main", pr_number=10, ci_green=True, approved=True),
        StackBranch(name="feat/b", base="feat/a", pr_number=11, ci_green=True, approved=False),
        StackBranch(name="feat/c", base="feat/b", pr_number=12, ci_green=True, approved=True),
    )
    assert select_merge_point(branches) == 10


def test_select_merge_point_picks_highest_shippable() -> None:
    branches = (
        StackBranch(name="feat/a", base="main", pr_number=10, ci_green=True, approved=True),
        StackBranch(name="feat/b", base="feat/a", pr_number=11, ci_green=True, approved=True),
        StackBranch(
            name="feat/c", base="feat/b", pr_number=12, ci_green=True, approved=True, draft=True
        ),
    )
    assert select_merge_point(branches) == 11


def test_plan_onto_checks_preconditions() -> None:
    plan = plan_onto(
        "feat/b",
        "feat/a",
        remote_head="abc123",
        last_pushed_head="abc123",
        downstack_merging=False,
    )
    assert plan.action == "onto"
    assert plan.push is False
    assert "git rebase --onto feat/a feat/b" in plan.commands

    with pytest.raises(StackPreconditionError, match="diverged"):
        plan_onto(
            "feat/b",
            "feat/a",
            remote_head="def456",
            last_pushed_head="abc123",
            downstack_merging=False,
        )

    with pytest.raises(StackPreconditionError, match="merge queue"):
        plan_onto(
            "feat/b",
            "feat/a",
            remote_head="abc123",
            last_pushed_head="abc123",
            downstack_merging=True,
        )


def test_plan_after_merge_never_pushes() -> None:
    plan = plan_after_merge("feat/a", ("feat/b",))
    assert plan.action == "after_merge"
    assert plan.push is False
    assert any("origin/main" in cmd for cmd in plan.commands)


def test_verify_stack_linkage_valid_linear_stack() -> None:
    from dataclasses import asdict

    from tau.contracts.stack import GraphiteBranchInfo, StackVerifyOptions
    from tau.domain.stack import format_stack_verify_report, verify_stack_linkage

    prs = (
        PRRef(number=10, base="main", head="feat/base"),
        PRRef(number=11, base="feat/base", head="feat/mid"),
        PRRef(number=12, base="feat/mid", head="feat/top"),
    )
    report = verify_stack_linkage(
        prs,
        stack_memberships={10: "stack:s1", 11: "stack:s1", 12: "stack:s1"},
        graphite_branches={
            "feat/base": GraphiteBranchInfo(
                branch="feat/base", parent="main", last_submitted_head="aaa"
            ),
            "feat/mid": GraphiteBranchInfo(
                branch="feat/mid", parent="feat/base", last_submitted_head="bbb"
            ),
            "feat/top": GraphiteBranchInfo(
                branch="feat/top", parent="feat/mid", last_submitted_head="ccc"
            ),
        },
        options=StackVerifyOptions(
            local_heads={"feat/base": "aaa", "feat/mid": "bbb", "feat/top": "ccc"},
            remote_heads={"feat/base": "aaa", "feat/mid": "bbb", "feat/top": "ccc"},
        ),
    )
    assert report.ok is True
    assert report.violations == ()
    assert report.checked_prs == 3
    assert report.graphite_checked is True
    assert "stack verify: OK" in format_stack_verify_report(report)
    payload = asdict(report)
    assert payload["ok"] is True
    assert payload["violations"] == ()


def test_verify_stack_linkage_orphaned_stacked_pr_fails_closed() -> None:
    from tau.domain.stack import format_stack_verify_report, verify_stack_linkage

    prs = (
        PRRef(number=10, base="main", head="feat/a"),
        PRRef(number=11, base="feat/a", head="feat/b"),
    )
    report = verify_stack_linkage(prs, stack_memberships={10: "stack:s1"})
    assert report.ok is False
    assert [v.code for v in report.violations] == ["orphaned_stacked_pr"]
    assert report.violations[0].pr_number == 11
    rendered = format_stack_verify_report(report)
    assert "stack verify: FAILED" in rendered
    assert "[orphaned_stacked_pr] PR #11" in rendered


def test_verify_stack_linkage_broken_parent_and_mismatch() -> None:
    from tau.contracts.stack import StackVerifyOptions
    from tau.domain.stack import verify_stack_linkage

    prs = (
        PRRef(number=10, base="main", head="feat/a"),
        PRRef(number=11, base="feat/deleted", head="feat/b"),
        PRRef(number=12, base="feat/a", head="feat/c"),
    )
    report = verify_stack_linkage(
        prs,
        stack_memberships={10: "stack:s1", 11: "stack:s1", 12: "stack:s2"},
        options=StackVerifyOptions(expected_parents={"feat/b": "feat/a"}),
    )
    assert report.ok is False
    codes = {v.code for v in report.violations}
    assert "missing_parent_pr" in codes
    assert "parent_base_mismatch" in codes
    assert "stack_split" in codes


def test_verify_stack_linkage_cycle_and_duplicate_branch() -> None:
    from tau.domain.stack import verify_stack_linkage

    prs = (
        PRRef(number=20, base="feat/y", head="feat/x"),
        PRRef(number=21, base="feat/x", head="feat/y"),
        PRRef(number=22, base="main", head="feat/x"),
    )
    report = verify_stack_linkage(
        prs,
        stack_memberships={20: "stack:c", 21: "stack:c", 22: "stack:c"},
    )
    assert report.ok is False
    codes = {v.code for v in report.violations}
    assert "stack_cycle" in codes
    assert "duplicate_branch" in codes


def test_verify_stack_linkage_graphite_untracked_and_drift() -> None:
    from tau.contracts.stack import GraphiteBranchInfo, StackVerifyOptions
    from tau.domain.stack import verify_stack_linkage

    prs = (
        PRRef(number=30, base="main", head="feat/a"),
        PRRef(number=31, base="feat/a", head="feat/b"),
        PRRef(number=32, base="feat/b", head="feat/c"),
    )
    report = verify_stack_linkage(
        prs,
        stack_memberships={30: "stack:g", 31: "stack:g", 32: "stack:g"},
        graphite_branches={
            "feat/a": GraphiteBranchInfo(
                branch="feat/a", parent="main", last_submitted_head="sha-a"
            ),
            "feat/b": GraphiteBranchInfo(
                branch="feat/b", parent="main", last_submitted_head="sha-old"
            ),
            # feat/c intentionally omitted -> untracked
        },
        options=StackVerifyOptions(
            local_heads={"feat/b": "sha-local"},
            remote_heads={"feat/b": "sha-remote"},
        ),
    )
    assert report.ok is False
    codes = {v.code for v in report.violations}
    assert "graphite_parent_mismatch" in codes
    assert "graphite_head_drift" in codes
    assert "graphite_untracked_branch" in codes
    assert "local_remote_head_drift" in codes


def test_verify_stack_linkage_require_graphite_fails_closed_when_cache_missing() -> None:
    from tau.domain.stack import verify_stack_linkage

    # Empty open_prs still fails closed when require_graphite=True and cache is None.
    empty_report = verify_stack_linkage(
        (),
        graphite_branches=None,
        require_graphite=True,
    )
    assert empty_report.ok is False
    assert empty_report.graphite_checked is True
    assert [v.code for v in empty_report.violations] == ["graphite_cache_missing"]

    # Default-base-only PRs also fail closed when require_graphite=True and cache is None.
    base_only_report = verify_stack_linkage(
        (PRRef(number=40, base="main", head="feat/root"),),
        graphite_branches=None,
        require_graphite=True,
    )
    assert base_only_report.ok is False
    assert [v.code for v in base_only_report.violations] == ["graphite_cache_missing"]
