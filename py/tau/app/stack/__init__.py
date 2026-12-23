"""Resource-oriented stack actions (`tau stack <verb>`, Model 0022)."""

from __future__ import annotations

from tau.contracts.pr import DraftRequiredError, NewPR
from tau.contracts.stack import StackPlan, StackStatus, StackTool, StackVerifyReport
from tau.domain.pr_gate import PROTECTED_BASE, require_draft_pr
from tau.domain.stack import (
    active_stack_top,
    check_single_stack,
    plan_after_merge,
    plan_onto,
    select_merge_point,
    verify_stack_linkage,
)


def status(*, tool: StackTool) -> StackStatus:
    """Report current stack topology, active top branch, and sound merge point."""
    branches = tool.stack_branches()
    open_prs = tool.open_prs()
    top = active_stack_top(open_prs) or (branches[-1].name if branches else None)
    return StackStatus(
        branches=branches,
        active_top=top,
        merge_point=select_merge_point(branches),
    )


def onto(
    target_base: str,
    *,
    branch: str | None = None,
    apply: bool = False,
    tool: StackTool,
) -> StackPlan:
    """Plan (or apply) rebasing `branch` onto `target_base` after checking preconditions."""
    target_branch = branch or tool.current_branch()
    plan = plan_onto(
        target_branch,
        target_base,
        remote_head=tool.remote_head(target_branch),
        last_pushed_head=tool.last_pushed_head(target_branch),
        downstack_merging=tool.downstack_merging(target_branch),
    )
    if apply:
        tool.rebase_onto(target_branch, target_base)
    return plan


def after_merge(
    merged_branch: str,
    *,
    apply: bool = False,
    tool: StackTool,
) -> StackPlan:
    """Plan (or apply) local-only sync for upstack branches after a downstack PR merges."""
    branches = tool.stack_branches()
    upstack = tuple(b.name for b in branches if b.base == merged_branch)
    plan = plan_after_merge(merged_branch, upstack)
    if apply and upstack:
        tool.sync_local_after_merge(merged_branch, upstack)
    return plan


def merge_point(*, tool: StackTool) -> int | None:
    """Select the highest PR whose entire downstack is green, approved, and non-draft."""
    return select_merge_point(tool.stack_branches())


def link(branch: str, parent: str, *, tool: StackTool) -> StackPlan:
    """Register parent-child branch linkage within the local stack."""
    tool.link_branch(branch, parent)
    return StackPlan(
        action="link",
        branch=branch,
        target_base=parent,
        commands=(f"git branch --set-upstream-to={parent} {branch}",),
        push=False,
        reason=f"Linked {branch} onto {parent}.",
    )


def submit(
    spec: NewPR,
    *,
    branch: str | None = None,
    allow_parallel_reason: str | None = None,
    tool: StackTool,
) -> int:
    """Submit a stack branch as a draft PR through the single-stack guard (#594, #654)."""
    if (draft_err := require_draft_pr(spec.draft)) is not None:
        raise DraftRequiredError(draft_err)
    target_branch = branch or tool.current_branch()
    effective_base = spec.base.strip() or PROTECTED_BASE
    check_single_stack(
        tool.open_prs(),
        target_base=effective_base,
        allow_parallel_reason=allow_parallel_reason,
    )
    return tool.submit_pr(
        branch=target_branch,
        base=effective_base,
        title=spec.title,
        body=spec.body,
        draft=spec.draft,
    )


def check(
    *,
    default_base: str = PROTECTED_BASE,
    require_graphite: bool = False,
    tool: StackTool,
) -> StackVerifyReport:
    """Verify post-restack stack-linkage integrity for all open PRs (#722)."""
    open_prs = tool.open_prs()
    memberships = tool.stack_memberships()
    graphite = tool.graphite_branches()
    return verify_stack_linkage(
        open_prs,
        stack_memberships=memberships,
        graphite_branches=graphite,
        require_graphite=require_graphite,
        default_base=default_base,
    )
