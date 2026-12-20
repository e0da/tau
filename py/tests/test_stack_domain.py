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
