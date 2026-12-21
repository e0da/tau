"""Pure domain logic for stacked PR operations and single-stack guard (Model 0022)."""

from __future__ import annotations

from collections.abc import Sequence

from tau.contracts.pr import PRRef
from tau.contracts.stack import (
    SingleStackViolation,
    StackBranch,
    StackPlan,
    StackPreconditionError,
)
from tau.domain.pr_gate import PROTECTED_BASE


def active_stack_top(
    open_prs: Sequence[PRRef],
    *,
    base: str = PROTECTED_BASE,
) -> str | None:
    """Return the top-most branch of the active stack rooted at `base`, or None."""
    main_prs = [pr for pr in open_prs if pr.base == base]
    if not main_prs:
        return None
    children: dict[str, list[str]] = {}
    for pr in open_prs:
        children.setdefault(pr.base, []).append(pr.head)
    top = main_prs[0].head
    visited = {base, top}
    while True:
        next_heads = [h for h in children.get(top, ()) if h not in visited]
        if not next_heads:
            return top
        top = next_heads[0]
        visited.add(top)


def check_single_stack(
    open_prs: Sequence[PRRef],
    *,
    target_base: str,
    allow_parallel_reason: str | None = None,
) -> None:
    """Enforce Model 0022 `inv_single_active_stack` (#654).

    Refuses opening a second `base=main` PR when an open PR off `main` already
    exists, unless a non-empty `allow_parallel_reason` is supplied.
    """
    effective_base = target_base.strip() or PROTECTED_BASE
    if effective_base != PROTECTED_BASE:
        return
    if allow_parallel_reason is not None and allow_parallel_reason.strip():
        return
    main_prs = tuple(pr for pr in open_prs if pr.base == PROTECTED_BASE)
    if not main_prs:
        return
    top = active_stack_top(open_prs, base=PROTECTED_BASE) or main_prs[0].head
    pr_list = ", ".join(f"#{pr.number}" for pr in main_prs)
    raise SingleStackViolation(
        f"Active stack already open off {PROTECTED_BASE} ({pr_list}; top: {top}). "
        f"Stack onto it with `tau stack onto {top}` or pass `--allow-parallel-reason <reason>`.",
        active_top=top,
        open_main_prs=tuple(pr.number for pr in main_prs),
    )


def select_merge_point(stack_prs: Sequence[StackBranch]) -> int | None:
    """Return the highest PR number whose entire downstack is green, approved, and non-draft."""
    selected: int | None = None
    for branch in stack_prs:
        if branch.pr_number is None or not (
            branch.ci_green and branch.approved and not branch.draft
        ):
            break
        selected = branch.pr_number
    return selected


def plan_onto(
    branch: str,
    target_base: str,
    *,
    remote_head: str,
    last_pushed_head: str,
    downstack_merging: bool,
) -> StackPlan:
    """Validate preconditions and plan rebasing `branch` onto `target_base`."""
    if not branch.strip() or not target_base.strip():
        raise StackPreconditionError("Both branch and target_base must be non-empty.")
    if branch == target_base:
        raise StackPreconditionError(f"Cannot rebase branch {branch!r} onto itself.")
    if downstack_merging:
        raise StackPreconditionError(
            f"Refusing `stack onto`: downstack of {branch!r} is currently in the merge queue."
        )
    if remote_head and last_pushed_head and remote_head != last_pushed_head:
        raise StackPreconditionError(
            f"Refusing `stack onto`: remote head ({remote_head}) diverged from "
            f"last pushed head ({last_pushed_head}) for {branch!r}."
        )
    return StackPlan(
        action="onto",
        branch=branch,
        target_base=target_base,
        commands=(f"git rebase --onto {target_base} {branch}",),
        push=False,
        reason="Preconditions satisfied; rebase locally without force-pushing.",
    )


def plan_after_merge(
    merged_branch: str,
    upstack_branches: Sequence[str],
) -> StackPlan:
    """Plan local-only retarget sync after a downstack PR merges (Model 0022)."""
    upstream = f"origin/{PROTECTED_BASE}"
    commands = tuple(
        f"git fetch origin {PROTECTED_BASE} && git branch --set-upstream-to={upstream} {b}"
        for b in upstack_branches
    )
    return StackPlan(
        action="after_merge",
        branch=merged_branch,
        target_base=PROTECTED_BASE,
        commands=commands,
        push=False,
        reason="GitHub retargets upstack PRs automatically; local sync only (never push).",
    )


def plan_auto_merge_pointer(
    *,
    pr_number: int,
    base_branch: str,
    armed_prs: tuple[int, ...] = (),
) -> str | None:
    """Enforce Model 0023 auto-merge pointer invariants (`inv_auto_merge_pointer_base_only`,
    `inv_no_premature_stack_merge`)."""
    if isinstance(pr_number, bool) or pr_number <= 0:
        raise ValueError(f"pr_number must be a positive integer, got {pr_number!r}")
    for armed in armed_prs:
        if isinstance(armed, bool) or armed <= 0:
            raise ValueError(f"armed_prs entries must be positive integers, got {armed!r}")
    if base_branch != PROTECTED_BASE:
        return (
            f"Model 0023 (inv_auto_merge_pointer_base_only): PR #{pr_number} targets "
            f"{base_branch!r}, not {PROTECTED_BASE!r}; refusing to arm auto-merge."
        )
    if armed_prs and armed_prs != (pr_number,):
        armed_list = ", ".join(f"#{n}" for n in armed_prs)
        return (
            f"Model 0023 (inv_no_premature_stack_merge): cannot arm auto-merge on PR #{pr_number} "
            f"while {armed_list} is already armed."
        )
    return None


def pr_stack_membership_error(
    *,
    base_branch: str,
    in_stack: bool,
    default_branch: str = PROTECTED_BASE,
    pr_number: int | None = None,
) -> str | None:
    """Enforce that non-default-branch PRs belong to a real GitHub Stack (#690)."""
    effective_default = default_branch.strip() or PROTECTED_BASE
    effective_base = base_branch.strip()
    pr_label = f"PR #{pr_number}" if pr_number is not None else "PR"
    if not effective_base:
        return (
            f"{pr_label} has an empty base branch; cannot verify GitHub Stack membership. "
            f"Pass a non-empty base branch or retarget onto {effective_default!r}."
        )
    if effective_base == effective_default:
        return None
    if in_stack:
        return None
    return (
        f"{pr_label} targets non-default base branch {effective_base!r} "
        f"(default: {effective_default!r}) without real GitHub Stack membership. "
        "Link the stack on GitHub with `gh stack link <pr1> <pr2> ...` "
        f"or retarget onto {effective_default!r}."
    )
