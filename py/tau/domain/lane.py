"""Pure domain reconciler and planner for agent lanes (TEP-0346).

Zero I/O: takes immutable snapshots of recorded lanes, observed reality, and policy,
and returns drift findings and dry-run plans.
"""

from __future__ import annotations

from pathlib import PurePosixPath

from tau.contracts.lane import (
    ActionKind,
    Drift,
    DriftKind,
    LaneRecord,
    LaneState,
    ObservedBranch,
    ObservedPane,
    ObservedPR,
    ObservedWorktree,
    ObservedWorld,
    PlanAction,
    ReconcileResult,
    ResourceKind,
    ResourceRef,
    WipPolicy,
)

_LEGAL_TRANSITIONS: dict[LaneState, frozenset[LaneState]] = {
    LaneState.PROVISIONED: frozenset({LaneState.ACTIVE, LaneState.RETIRED}),
    LaneState.ACTIVE: frozenset({LaneState.WAITING, LaneState.IDLE, LaneState.RETIRED}),
    LaneState.WAITING: frozenset({LaneState.ACTIVE, LaneState.RETIRED}),
    LaneState.IDLE: frozenset({LaneState.ACTIVE, LaneState.RETIRED}),
    LaneState.RETIRED: frozenset(),
}

_OwnerMap = dict[tuple[str, str], LaneRecord]


class LaneTransitionError(ValueError):
    """Raised when an illegal lane state transition is requested."""


class RetireRefusedError(ValueError):
    """Raised when retiring a lane with open PRs or unpushed commits lacks a handoff owner."""


def can_transition(current: LaneState, target: LaneState) -> bool:
    """Return True iff moving from `current` to `target` is legal per TEP-0346."""
    return target in _LEGAL_TRANSITIONS[current]


def validate_transition(current: LaneState, target: LaneState) -> None:
    """Raise LaneTransitionError if moving from `current` to `target` is illegal."""
    if not can_transition(current, target):
        raise LaneTransitionError(f"cannot transition lane from {current} to {target}")


def is_within_agent_root(path: str, agent_root: str) -> bool:
    """Return True iff `path` is inside `agent_root` (REQ-3)."""
    norm_path = PurePosixPath(path)
    norm_root = PurePosixPath(agent_root)
    return norm_path == norm_root or norm_root in norm_path.parents


def evaluate_wip_cap(observed: ObservedWorld, policy: WipPolicy) -> tuple[int, bool]:
    """Count open PRs awaiting human review and whether the WIP cap is reached (REQ-7)."""
    awaiting = sum(1 for pr in observed.prs if pr.state == "open" and pr.awaiting_human_review)
    return awaiting, awaiting >= policy.max_awaiting_review


def _active_owners(recorded: tuple[LaneRecord, ...]) -> _OwnerMap:
    """Map (resource_kind, resource_id) -> owning non-retired LaneRecord."""
    owners: _OwnerMap = {}
    for lane in recorded:
        if lane.state == LaneState.RETIRED:
            continue
        for ref in lane.resources:
            owners[(ref.kind, ref.id)] = lane
    return owners


def _reconcile_panes(
    panes: tuple[ObservedPane, ...], owners: _OwnerMap, policy: WipPolicy
) -> list[Drift]:
    drifts: list[Drift] = []
    for pane in panes:
        owner = owners.get((ResourceKind.PANE, pane.pane_id))
        if owner is None:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=pane.pane_id,
                    detail=f"orphaned pane on {pane.host}",
                )
            )
            continue
        if pane.cwd is not None and not is_within_agent_root(pane.cwd, policy.agent_root):
            drifts.append(
                Drift(
                    kind=DriftKind.WRONG_PLACE,
                    target=pane.cwd,
                    detail=f"pane {pane.pane_id} cwd is outside agent_root {policy.agent_root}",
                    lane_id=owner.lane_id,
                )
            )
        if pane.screen_status == "stuck":
            drifts.append(
                Drift(
                    kind=DriftKind.STUCK_HARNESS,
                    target=pane.pane_id,
                    detail=f"harness stuck on {pane.stuck_kind or 'unknown'}",
                    lane_id=owner.lane_id,
                    screen_snippet=pane.screen_snippet,
                )
            )
    return drifts


def _reconcile_worktrees(
    worktrees: tuple[ObservedWorktree, ...], owners: _OwnerMap, policy: WipPolicy
) -> list[Drift]:
    drifts: list[Drift] = []
    for wt in worktrees:
        owner = owners.get((ResourceKind.WORKTREE, wt.path))
        if not is_within_agent_root(wt.path, policy.agent_root):
            drifts.append(
                Drift(
                    kind=DriftKind.WRONG_PLACE,
                    target=wt.path,
                    detail=f"worktree is outside agent_root {policy.agent_root}",
                    lane_id=owner.lane_id if owner is not None else None,
                    unpushed_count=wt.unpushed_count,
                    clean=wt.clean,
                )
            )
        elif owner is None:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=wt.path,
                    detail=f"orphaned worktree ({wt.repo}@{wt.branch or 'detached'})",
                    unpushed_count=wt.unpushed_count,
                    clean=wt.clean,
                )
            )
    return drifts


def _reconcile_orphans(observed: ObservedWorld, owners: _OwnerMap) -> list[Drift]:
    drifts: list[Drift] = []
    for br in observed.branches:
        if (ResourceKind.BRANCH, br.ref_id) not in owners:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=br.ref_id,
                    detail=f"orphaned branch with {br.unpushed_count} unpushed commit(s)",
                    unpushed_count=br.unpushed_count,
                    clean=br.clean,
                )
            )
    for extra in observed.extra_resources:
        if (extra.kind, extra.id) not in owners:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=f"{extra.kind}:{extra.id}",
                    detail=f"orphaned {extra.kind} resource",
                )
            )
    return drifts


def _reconcile_lanes(
    recorded: tuple[LaneRecord, ...], prs_by_ref: dict[str, ObservedPR]
) -> list[Drift]:
    drifts: list[Drift] = []
    for lane in recorded:
        if lane.state == LaneState.RETIRED:
            continue
        owned_prs = [
            prs_by_ref[ref.id]
            for ref in lane.resources
            if ref.kind == ResourceKind.PR and ref.id in prs_by_ref
        ]
        if owned_prs and all(pr.state == "merged" for pr in owned_prs):
            drifts.append(
                Drift(
                    kind=DriftKind.FINISHED_BUT_HELD,
                    target=lane.lane_id,
                    detail="all owned pull requests are merged",
                    lane_id=lane.lane_id,
                )
            )
        if lane.state == LaneState.IDLE and lane.waiting_on is None:
            drifts.append(
                Drift(
                    kind=DriftKind.IDLE_LANE,
                    target=lane.lane_id,
                    detail="lane is idle with nothing to wait on",
                    lane_id=lane.lane_id,
                )
            )
    return drifts


def reconcile(
    recorded: tuple[LaneRecord, ...],
    observed: ObservedWorld,
    policy: WipPolicy,
) -> ReconcileResult:
    """Reconcile recorded lanes against observed reality and return all detected drift."""
    owners = _active_owners(recorded)
    prs_by_ref = {pr.ref_id: pr for pr in observed.prs}
    drifts: list[Drift] = [
        *_reconcile_panes(observed.panes, owners, policy),
        *_reconcile_worktrees(observed.worktrees, owners, policy),
        *_reconcile_orphans(observed, owners),
        *_reconcile_lanes(recorded, prs_by_ref),
    ]

    awaiting, over_cap = evaluate_wip_cap(observed, policy)
    if over_cap:
        drifts.append(
            Drift(
                kind=DriftKind.OVER_CAP,
                target="review_queue",
                detail=f"{awaiting} PRs awaiting human review (cap {policy.max_awaiting_review})",
            )
        )

    return ReconcileResult(
        drifts=tuple(drifts),
        awaiting_human_review=awaiting,
        wip_cap=policy.max_awaiting_review,
    )


def _tidy_orphan(
    target: str,
    branches: dict[str, ObservedBranch],
    worktrees: dict[str, ObservedWorktree],
    panes: dict[str, ObservedPane],
    policy: WipPolicy,
) -> PlanAction | None:
    action: PlanAction | None = None
    if target in branches:
        br = branches[target]
        if br.unpushed_count == 0 and br.clean:
            action = PlanAction(
                kind=ActionKind.DELETE_BRANCH,
                target=br.ref_id,
                reason="clean, pushed orphaned branch",
                host=br.host,
            )
    elif target in worktrees:
        wt = worktrees[target]
        if wt.unpushed_count == 0 and wt.clean and is_within_agent_root(wt.path, policy.agent_root):
            action = PlanAction(
                kind=ActionKind.REMOVE_WORKTREE,
                target=wt.path,
                reason="clean, pushed orphaned worktree",
                host=wt.host,
            )
    elif target in panes:
        pane = panes[target]
        action = PlanAction(
            kind=ActionKind.CLOSE_PANE,
            target=pane.pane_id,
            reason="orphaned pane",
            host=pane.host,
        )
    return action


def _tidy_finished_lane(
    lane: LaneRecord,
    branches: dict[str, ObservedBranch],
    worktrees: dict[str, ObservedWorktree],
    policy: WipPolicy,
) -> list[PlanAction]:
    actions: list[PlanAction] = []
    for ref in lane.resources:
        if ref.kind == ResourceKind.WORKTREE and ref.id in worktrees:
            wt = worktrees[ref.id]
            if (
                wt.clean
                and wt.unpushed_count == 0
                and is_within_agent_root(wt.path, policy.agent_root)
            ):
                actions.append(
                    PlanAction(
                        kind=ActionKind.REMOVE_WORKTREE,
                        target=wt.path,
                        reason=f"PR merged for lane {lane.lane_id}",
                        lane_id=lane.lane_id,
                        host=wt.host,
                    )
                )
        elif ref.kind == ResourceKind.BRANCH and ref.id in branches:
            br = branches[ref.id]
            if br.clean and br.unpushed_count == 0:
                actions.append(
                    PlanAction(
                        kind=ActionKind.DELETE_BRANCH,
                        target=br.ref_id,
                        reason=f"PR merged for lane {lane.lane_id}",
                        lane_id=lane.lane_id,
                        host=br.host,
                    )
                )
    return actions


def plan_tidy(
    recorded: tuple[LaneRecord, ...],
    observed: ObservedWorld,
    policy: WipPolicy,
) -> tuple[PlanAction, ...]:
    """Build the safe dry-run tidy plan (D2, REQ-1, REQ-2, REQ-3).

    Never deletes or moves anything outside `agent_root`, never deletes dirty
    worktrees, and never deletes branches/worktrees with unpushed commits.
    """
    result = reconcile(recorded, observed, policy)
    actions: list[PlanAction] = []

    worktrees = {wt.path: wt for wt in observed.worktrees}
    branches = {br.ref_id: br for br in observed.branches}
    panes = {p.pane_id: p for p in observed.panes}
    lanes = {lane.lane_id: lane for lane in recorded}

    for drift in result.drifts:
        if drift.kind == DriftKind.ORPHANED_RESOURCE:
            action = _tidy_orphan(drift.target, branches, worktrees, panes, policy)
            if action is not None:
                actions.append(action)
        elif drift.kind == DriftKind.FINISHED_BUT_HELD and drift.lane_id is not None:
            actions.extend(_tidy_finished_lane(lanes[drift.lane_id], branches, worktrees, policy))
        elif drift.kind == DriftKind.IDLE_LANE and drift.lane_id is not None:
            lane = lanes[drift.lane_id]
            actions.append(
                PlanAction(
                    kind=ActionKind.WRITE_HANDOFF,
                    target=lane.lane_id,
                    reason="retiring idle lane",
                    lane_id=lane.lane_id,
                    host=lane.host,
                )
            )
            actions.append(
                PlanAction(
                    kind=ActionKind.RETIRE_LANE,
                    target=lane.lane_id,
                    reason="retiring idle lane",
                    lane_id=lane.lane_id,
                    host=lane.host,
                )
            )

    return tuple(actions)


def _retire_resource_action(
    lane: LaneRecord,
    ref: ResourceRef,
    branches: dict[str, ObservedBranch],
    worktrees: dict[str, ObservedWorktree],
    policy: WipPolicy,
) -> PlanAction | None:
    host = ref.host or lane.host
    action: PlanAction | None = None
    if ref.kind == ResourceKind.PANE:
        action = PlanAction(
            kind=ActionKind.CLOSE_PANE,
            target=ref.id,
            reason=f"release pane for retired lane {lane.lane_id}",
            lane_id=lane.lane_id,
            host=host,
        )
    elif ref.kind == ResourceKind.WORKTREE and is_within_agent_root(ref.id, policy.agent_root):
        wt = worktrees.get(ref.id)
        if wt is None or (wt.clean and wt.unpushed_count == 0):
            action = PlanAction(
                kind=ActionKind.REMOVE_WORKTREE,
                target=ref.id,
                reason=f"release worktree for retired lane {lane.lane_id}",
                lane_id=lane.lane_id,
                host=host,
            )
    elif ref.kind == ResourceKind.BRANCH:
        br = branches.get(ref.id)
        if br is None or (br.clean and br.unpushed_count == 0):
            action = PlanAction(
                kind=ActionKind.DELETE_BRANCH,
                target=ref.id,
                reason=f"release branch for retired lane {lane.lane_id}",
                lane_id=lane.lane_id,
                host=host,
            )
    elif ref.kind not in {ResourceKind.PR, ResourceKind.CLONE, ResourceKind.WORKTREE}:
        action = PlanAction(
            kind=ActionKind.RELEASE_RESOURCE,
            target=f"{ref.kind}:{ref.id}",
            reason=f"release {ref.kind} for retired lane {lane.lane_id}",
            lane_id=lane.lane_id,
            host=host,
        )
    return action


def plan_retire(
    lane: LaneRecord,
    observed: ObservedWorld,
    policy: WipPolicy,
    *,
    hand_off_to: str | None = None,
) -> tuple[PlanAction, ...]:
    """Plan handoff-first retirement of `lane` (REQ-5).

    Writes the handoff to Bus KV before releasing any resource. Refuses if `lane`
    owns open PRs or unpushed commits unless `hand_off_to` is provided.
    """
    validate_transition(lane.state, LaneState.RETIRED)

    prs = {pr.ref_id: pr for pr in observed.prs}
    branches = {br.ref_id: br for br in observed.branches}
    worktrees = {wt.path: wt for wt in observed.worktrees}

    open_prs = [
        ref.id
        for ref in lane.resources
        if ref.kind == ResourceKind.PR and ref.id in prs and prs[ref.id].state == "open"
    ]
    unpushed = [
        ref.id
        for ref in lane.resources
        if (
            ref.kind == ResourceKind.BRANCH
            and ref.id in branches
            and branches[ref.id].unpushed_count > 0
        )
        or (
            ref.kind == ResourceKind.WORKTREE
            and ref.id in worktrees
            and worktrees[ref.id].unpushed_count > 0
        )
    ]

    if (open_prs or unpushed) and not hand_off_to:
        raise RetireRefusedError(
            f"cannot retire lane {lane.lane_id} with open PRs ({open_prs}) or "
            f"unpushed work ({unpushed}) without --hand-off-to"
        )

    actions: list[PlanAction] = [
        PlanAction(
            kind=ActionKind.WRITE_HANDOFF,
            target=lane.lane_id,
            reason=f"write handoff (owner={hand_off_to or 'none'}) before release",
            lane_id=lane.lane_id,
            host=lane.host,
        )
    ]
    for ref in lane.resources:
        action = _retire_resource_action(lane, ref, branches, worktrees, policy)
        if action is not None:
            actions.append(action)

    actions.append(
        PlanAction(
            kind=ActionKind.RETIRE_LANE,
            target=lane.lane_id,
            reason=f"mark lane {lane.lane_id} retired in Bus KV",
            lane_id=lane.lane_id,
            host=lane.host,
        )
    )
    return tuple(actions)
