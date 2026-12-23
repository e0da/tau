"""Pure domain logic for stacked PR operations and single-stack guard (Model 0022)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from tau.contracts.pr import PRRef
from tau.contracts.stack import (
    GraphiteBranchInfo,
    SingleStackViolation,
    StackBranch,
    StackPlan,
    StackPreconditionError,
    StackVerifyOptions,
    StackVerifyReport,
    StackViolation,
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


def _index_open_prs(
    open_prs: Sequence[PRRef],
) -> tuple[dict[str, PRRef], list[StackViolation]]:
    prs_by_head: dict[str, PRRef] = {}
    violations: list[StackViolation] = []
    for pr in open_prs:
        if pr.head in prs_by_head:
            violations.append(
                StackViolation(
                    code="duplicate_branch",
                    message=(
                        f"Branch {pr.head!r} is the head of multiple open PRs "
                        f"(#{prs_by_head[pr.head].number} and #{pr.number})."
                    ),
                    pr_number=pr.number,
                    branch=pr.head,
                )
            )
        else:
            prs_by_head[pr.head] = pr
    return prs_by_head, violations


def _find_cycle_from(
    start: str,
    prs_by_head: Mapping[str, PRRef],
    default_base: str,
) -> tuple[str, ...] | None:
    seen: list[str] = []
    seen_set: set[str] = set()
    curr = start
    while curr != default_base and curr in prs_by_head:
        if curr in seen_set:
            return tuple(seen[seen.index(curr) :])
        seen.append(curr)
        seen_set.add(curr)
        curr = prs_by_head[curr].base
    return None


def _detect_stack_cycles(
    open_prs: Sequence[PRRef],
    prs_by_head: Mapping[str, PRRef],
    default_base: str,
) -> list[StackViolation]:
    violations: list[StackViolation] = []
    reported: set[str] = set()
    for pr in open_prs:
        if pr.head in reported:
            continue
        cycle_nodes = _find_cycle_from(pr.head, prs_by_head, default_base)
        if cycle_nodes is None:
            continue
        reported.update(cycle_nodes)
        head = cycle_nodes[0]
        chain = " -> ".join([*cycle_nodes, head])
        violations.append(
            StackViolation(
                code="stack_cycle",
                message=f"Cycle detected in stack base-branch chain: {chain}.",
                pr_number=prs_by_head[head].number,
                branch=head,
            )
        )
    return violations


def _check_pr_linkage(
    pr: PRRef,
    prs_by_head: Mapping[str, PRRef],
    memberships: Mapping[int, str],
    expected_parents: Mapping[str, str] | None,
    default_base: str,
) -> list[StackViolation]:
    violations: list[StackViolation] = []
    if expected_parents and pr.head in expected_parents and pr.base != expected_parents[pr.head]:
        violations.append(
            StackViolation(
                code="parent_base_mismatch",
                message=(
                    f"PR #{pr.number} ({pr.head}) has base {pr.base!r}, "
                    f"expected parent {expected_parents[pr.head]!r}."
                ),
                pr_number=pr.number,
                branch=pr.head,
            )
        )
    if pr.base == default_base:
        return violations
    stack_id = memberships.get(pr.number, "").strip()
    if not stack_id:
        violations.append(
            StackViolation(
                code="orphaned_stacked_pr",
                message=(
                    f"Stacked PR #{pr.number} ({pr.head} -> {pr.base}) is not linked in any stack."
                ),
                pr_number=pr.number,
                branch=pr.head,
            )
        )
    parent_pr = prs_by_head.get(pr.base)
    if parent_pr is None:
        violations.append(
            StackViolation(
                code="missing_parent_pr",
                message=(
                    f"Stacked PR #{pr.number} ({pr.head}) targets base {pr.base!r}, "
                    f"which has no matching open parent PR."
                ),
                pr_number=pr.number,
                branch=pr.head,
            )
        )
    elif stack_id:
        parent_stack_id = memberships.get(parent_pr.number, "").strip()
        if parent_stack_id and parent_stack_id != stack_id:
            violations.append(
                StackViolation(
                    code="stack_split",
                    message=(
                        f"PR #{pr.number} ({pr.head}) is in stack {stack_id!r}, "
                        f"but its parent PR #{parent_pr.number} ({parent_pr.head}) "
                        f"is in stack {parent_stack_id!r}."
                    ),
                    pr_number=pr.number,
                    branch=pr.head,
                )
            )
    return violations


def _check_graphite_branch(
    pr: PRRef,
    gt_map: Mapping[str, GraphiteBranchInfo],
    remote_heads: Mapping[str, str] | None,
) -> list[StackViolation]:
    gt_info = gt_map.get(pr.head)
    if gt_info is None:
        return [
            StackViolation(
                code="graphite_untracked_branch",
                message=f"Stacked PR #{pr.number} ({pr.head}) is not tracked in Graphite.",
                pr_number=pr.number,
                branch=pr.head,
            )
        ]
    violations: list[StackViolation] = []
    if gt_info.parent != pr.base:
        violations.append(
            StackViolation(
                code="graphite_parent_mismatch",
                message=(
                    f"Graphite parent for {pr.head!r} is {gt_info.parent!r}, "
                    f"but PR #{pr.number} base is {pr.base!r}."
                ),
                pr_number=pr.number,
                branch=pr.head,
            )
        )
    if (
        remote_heads
        and pr.head in remote_heads
        and gt_info.last_submitted_head
        and gt_info.last_submitted_head != remote_heads[pr.head]
    ):
        violations.append(
            StackViolation(
                code="graphite_head_drift",
                message=(
                    f"Graphite last submitted head for {pr.head!r} "
                    f"({gt_info.last_submitted_head}) does not match "
                    f"remote head ({remote_heads[pr.head]})."
                ),
                pr_number=pr.number,
                branch=pr.head,
            )
        )
    return violations


def _check_head_drift(
    pr: PRRef,
    local_heads: Mapping[str, str] | None,
    remote_heads: Mapping[str, str] | None,
) -> list[StackViolation]:
    if (
        local_heads
        and remote_heads
        and pr.head in local_heads
        and pr.head in remote_heads
        and local_heads[pr.head] != remote_heads[pr.head]
    ):
        return [
            StackViolation(
                code="local_remote_head_drift",
                message=(
                    f"Local head for {pr.head!r} ({local_heads[pr.head]}) "
                    f"does not match remote head ({remote_heads[pr.head]})."
                ),
                pr_number=pr.number,
                branch=pr.head,
            )
        ]
    return []


def verify_stack_linkage(
    open_prs: Sequence[PRRef],
    *,
    stack_memberships: Mapping[int, str] | None = None,
    graphite_branches: Mapping[str, GraphiteBranchInfo] | None = None,
    require_graphite: bool = False,
    default_base: str = PROTECTED_BASE,
    options: StackVerifyOptions | None = None,
) -> StackVerifyReport:
    """Verify post-restack stack-linkage integrity across open PRs (#722)."""
    opts = options or StackVerifyOptions()
    memberships = stack_memberships or {}
    graphite_checked = require_graphite or graphite_branches is not None
    gt_map = graphite_branches or {}

    prs_by_head, violations = _index_open_prs(open_prs)
    if require_graphite and graphite_branches is None:
        violations.append(
            StackViolation(
                code="graphite_cache_missing",
                message=(
                    "Graphite tracking metadata is required (--require-graphite) but unavailable."
                ),
            )
        )
    violations.extend(_detect_stack_cycles(open_prs, prs_by_head, default_base))
    for pr in open_prs:
        violations.extend(
            _check_pr_linkage(pr, prs_by_head, memberships, opts.expected_parents, default_base)
        )
        if graphite_checked and pr.base != default_base:
            violations.extend(_check_graphite_branch(pr, gt_map, opts.remote_heads))
        violations.extend(_check_head_drift(pr, opts.local_heads, opts.remote_heads))

    return StackVerifyReport(
        ok=len(violations) == 0,
        violations=tuple(violations),
        checked_prs=len(open_prs),
        default_base=default_base,
        graphite_checked=graphite_checked,
    )


def format_stack_verify_report(report: StackVerifyReport) -> str:
    """Format a `StackVerifyReport` into deterministic human-readable text."""
    status = "OK" if report.ok else "FAILED"
    lines = [
        f"stack verify: {status} "
        f"(checked_prs={report.checked_prs}, violations={len(report.violations)}, "
        f"graphite_checked={report.graphite_checked})"
    ]
    for v in report.violations:
        loc = f"PR #{v.pr_number}" if v.pr_number is not None else v.branch or "stack"
        lines.append(f"  [{v.code}] {loc}: {v.message}")
    return "\n".join(lines)
