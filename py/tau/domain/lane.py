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
    Handoff,
    LaneRecord,
    LaneState,
    ObservedBranch,
    ObservedClone,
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

# Resource ownership key: (host_or_none, kind, id). PRs are global (host=None).
_ResourceKey = tuple[str | None, str, str]
_OwnerMap = dict[_ResourceKey, LaneRecord]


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
    """Return True iff canonical absolute `path` is inside `agent_root` (REQ-3).

    Rejects relative paths and unresolved `..` traversal components.
    """
    norm_path = PurePosixPath(path)
    norm_root = PurePosixPath(agent_root)
    if not norm_path.is_absolute() or not norm_root.is_absolute():
        return False
    if ".." in norm_path.parts or ".." in norm_root.parts:
        return False
    return norm_path == norm_root or norm_root in norm_path.parents


def evaluate_wip_cap(observed: ObservedWorld, policy: WipPolicy) -> tuple[int, bool]:
    """Count open PRs awaiting human review and whether the WIP cap is reached (REQ-7)."""
    awaiting = sum(1 for pr in observed.prs if pr.state == "open" and pr.awaiting_human_review)
    return awaiting, awaiting >= policy.max_awaiting_review


def _ref_key(ref: ResourceRef, lane_host: str) -> _ResourceKey:
    host = None if ref.kind == ResourceKind.PR else (ref.host or lane_host)
    return (host, ref.kind, ref.id)


def _active_owners(
    recorded: tuple[LaneRecord, ...],
) -> tuple[_OwnerMap, list[Drift], set[_ResourceKey]]:
    """Map (host, kind, id) -> owning non-retired LaneRecord, reporting duplicate claims."""
    owners: _OwnerMap = {}
    conflicts: list[Drift] = []
    conflicted_keys: set[_ResourceKey] = set()
    for lane in recorded:
        if lane.state == LaneState.RETIRED:
            continue
        for ref in lane.resources:
            key = _ref_key(ref, lane.host)
            existing = owners.get(key)
            if existing is not None and existing.lane_id != lane.lane_id:
                conflicted_keys.add(key)
                conflicts.append(
                    Drift(
                        kind=DriftKind.OWNERSHIP_CONFLICT,
                        target=f"{ref.kind}:{ref.id}",
                        detail=(
                            f"claimed by both {existing.lane_id} and {lane.lane_id}"
                            f" (host={key[0] or 'global'})"
                        ),
                        lane_id=lane.lane_id,
                    )
                )
            else:
                owners[key] = lane
    return owners, conflicts, conflicted_keys


def _reconcile_panes(
    panes: tuple[ObservedPane, ...], owners: _OwnerMap, policy: WipPolicy
) -> list[Drift]:
    drifts: list[Drift] = []
    for pane in panes:
        owner = owners.get((pane.host, ResourceKind.PANE, pane.pane_id))
        if pane.cwd is not None and not is_within_agent_root(pane.cwd, policy.agent_root):
            drifts.append(
                Drift(
                    kind=DriftKind.WRONG_PLACE,
                    target=pane.cwd,
                    detail=f"pane {pane.pane_id} cwd is outside agent_root {policy.agent_root}",
                    lane_id=owner.lane_id if owner is not None else None,
                )
            )
            continue
        if owner is None:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=pane.pane_id,
                    detail=f"orphaned pane on {pane.host}",
                )
            )
            continue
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


def _reconcile_clones(
    clones: tuple[ObservedClone, ...], owners: _OwnerMap, policy: WipPolicy
) -> list[Drift]:
    drifts: list[Drift] = []
    for clone in clones:
        owner = owners.get((clone.host, ResourceKind.CLONE, clone.path))
        if not is_within_agent_root(clone.path, policy.agent_root):
            drifts.append(
                Drift(
                    kind=DriftKind.WRONG_PLACE,
                    target=clone.path,
                    detail=f"clone is outside agent_root {policy.agent_root}",
                    lane_id=owner.lane_id if owner is not None else None,
                )
            )
        elif owner is None:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=clone.path,
                    detail=f"orphaned clone ({clone.repo}) on {clone.host}",
                )
            )
    return drifts


def _reconcile_worktrees(
    worktrees: tuple[ObservedWorktree, ...], owners: _OwnerMap, policy: WipPolicy
) -> list[Drift]:
    drifts: list[Drift] = []
    for wt in worktrees:
        owner = owners.get((wt.host, ResourceKind.WORKTREE, wt.path))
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
        if (br.host, ResourceKind.BRANCH, br.ref_id) not in owners:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=br.ref_id,
                    detail=(
                        f"orphaned branch on {br.host} with {br.unpushed_count} unpushed commit(s)"
                    ),
                    unpushed_count=br.unpushed_count,
                    clean=br.clean,
                )
            )
    for pr in observed.prs:
        if pr.state == "open" and (None, ResourceKind.PR, pr.ref_id) not in owners:
            drifts.append(
                Drift(
                    kind=DriftKind.ORPHANED_RESOURCE,
                    target=pr.ref_id,
                    detail=f"orphaned open PR {pr.ref_id}",
                )
            )
    for extra in observed.extra_resources:
        if (extra.host, extra.kind, extra.id) not in owners:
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
        pr_refs = [ref.id for ref in lane.resources if ref.kind == ResourceKind.PR]
        if pr_refs and all(
            ref_id in prs_by_ref and prs_by_ref[ref_id].state == "merged" for ref_id in pr_refs
        ):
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
    owners, conflicts, _ = _active_owners(recorded)
    prs_by_ref = {pr.ref_id: pr for pr in observed.prs}
    drifts: list[Drift] = [
        *conflicts,
        *_reconcile_panes(observed.panes, owners, policy),
        *_reconcile_clones(observed.clones, owners, policy),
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


def _lane_open_and_unpushed(
    lane: LaneRecord,
    prs: dict[str, ObservedPR],
    branches: dict[tuple[str, str], ObservedBranch],
    worktrees: dict[tuple[str, str], ObservedWorktree],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    open_prs = tuple(
        ref.id
        for ref in lane.resources
        if ref.kind == ResourceKind.PR
        and (ref.id not in prs or prs[ref.id].state not in {"merged", "closed"})
    )
    unpushed: list[str] = []
    for ref in lane.resources:
        host = ref.host or lane.host
        if ref.kind == ResourceKind.BRANCH:
            br = branches.get((host, ref.id))
            if br is not None and br.unpushed_count > 0:
                unpushed.append(ref.id)
        elif ref.kind == ResourceKind.WORKTREE:
            wt = worktrees.get((host, ref.id))
            if wt is not None and wt.unpushed_count > 0:
                unpushed.append(ref.id)
    return open_prs, tuple(unpushed)


_HARNESS_COMMANDS = frozenset({"claude", "codex", "agy", "antigravity"})


def _is_harness_command(command: str | None) -> bool:
    if not command:
        return False
    parts = command.strip().split()
    if not parts:
        return False
    exe = PurePosixPath(parts[0]).name.lower()
    return exe in _HARNESS_COMMANDS


def _tidy_orphans(
    observed: ObservedWorld, owners: _OwnerMap, policy: WipPolicy
) -> list[PlanAction]:
    actions: list[PlanAction] = []
    # Remove worktrees before deleting branches so git does not reject checked-out branches.
    for wt in observed.worktrees:
        if (
            (wt.host, ResourceKind.WORKTREE, wt.path) not in owners
            and wt.unpushed_count == 0
            and wt.clean
            and is_within_agent_root(wt.path, policy.agent_root)
        ):
            actions.append(
                PlanAction(
                    kind=ActionKind.REMOVE_WORKTREE,
                    target=wt.path,
                    reason="clean, pushed orphaned worktree",
                    host=wt.host,
                )
            )
    for br in observed.branches:
        if (
            (br.host, ResourceKind.BRANCH, br.ref_id) not in owners
            and br.unpushed_count == 0
            and br.clean
        ):
            actions.append(
                PlanAction(
                    kind=ActionKind.DELETE_BRANCH,
                    target=br.ref_id,
                    reason="clean, pushed orphaned branch",
                    host=br.host,
                )
            )
    for pane in observed.panes:
        in_root = pane.cwd is not None and is_within_agent_root(pane.cwd, policy.agent_root)
        is_idle_harness = pane.screen_status in {"idle", "exited"} and _is_harness_command(
            pane.command
        )
        if (
            (pane.host, ResourceKind.PANE, pane.pane_id) not in owners
            and in_root
            and is_idle_harness
        ):
            actions.append(
                PlanAction(
                    kind=ActionKind.CLOSE_PANE,
                    target=pane.pane_id,
                    reason="idle orphaned pane",
                    host=pane.host,
                )
            )
    return actions


def _tidy_finished_lane(
    lane: LaneRecord,
    branches: dict[tuple[str, str], ObservedBranch],
    worktrees: dict[tuple[str, str], ObservedWorktree],
    conflicted_keys: set[_ResourceKey],
    policy: WipPolicy,
) -> list[PlanAction]:
    wt_actions: list[PlanAction] = []
    br_actions: list[PlanAction] = []
    for ref in lane.resources:
        host = ref.host or lane.host
        if (host, ref.kind, ref.id) in conflicted_keys:
            continue
        if ref.kind == ResourceKind.WORKTREE:
            wt = worktrees.get((host, ref.id))
            if (
                wt is not None
                and wt.clean
                and wt.unpushed_count == 0
                and is_within_agent_root(wt.path, policy.agent_root)
            ):
                wt_actions.append(
                    PlanAction(
                        kind=ActionKind.REMOVE_WORKTREE,
                        target=wt.path,
                        reason=f"PR merged for lane {lane.lane_id}",
                        lane_id=lane.lane_id,
                        host=wt.host,
                    )
                )
        elif ref.kind == ResourceKind.BRANCH:
            br = branches.get((host, ref.id))
            if br is not None and br.clean and br.unpushed_count == 0:
                br_actions.append(
                    PlanAction(
                        kind=ActionKind.DELETE_BRANCH,
                        target=br.ref_id,
                        reason=f"PR merged for lane {lane.lane_id}",
                        lane_id=lane.lane_id,
                        host=br.host,
                    )
                )
    return [*wt_actions, *br_actions]


def plan_tidy(
    recorded: tuple[LaneRecord, ...],
    observed: ObservedWorld,
    policy: WipPolicy,
) -> tuple[PlanAction, ...]:
    """Build the safe dry-run tidy plan (D2, REQ-1, REQ-2, REQ-3, REQ-5).

    Never deletes or moves anything outside `agent_root`, never deletes dirty
    worktrees, never deletes branches/worktrees with unpushed commits, and
    never retires an idle lane that owns open PRs or unpushed commits.
    """
    owners, _, conflicted_keys = _active_owners(recorded)
    result = reconcile(recorded, observed, policy)
    actions: list[PlanAction] = _tidy_orphans(observed, owners, policy)

    worktrees = {(wt.host, wt.path): wt for wt in observed.worktrees}
    branches = {(br.host, br.ref_id): br for br in observed.branches}
    prs = {pr.ref_id: pr for pr in observed.prs}
    lanes = {lane.lane_id: lane for lane in recorded}

    for drift in result.drifts:
        if drift.kind == DriftKind.FINISHED_BUT_HELD and drift.lane_id is not None:
            actions.extend(
                _tidy_finished_lane(
                    lanes[drift.lane_id], branches, worktrees, conflicted_keys, policy
                )
            )
        elif drift.kind == DriftKind.IDLE_LANE and drift.lane_id is not None:
            lane = lanes[drift.lane_id]
            open_prs, unpushed = _lane_open_and_unpushed(lane, prs, branches, worktrees)
            if not open_prs and not unpushed:
                handoff = Handoff(lane_id=lane.lane_id, summary="retiring idle lane")
                actions.append(
                    PlanAction(
                        kind=ActionKind.WRITE_HANDOFF,
                        target=lane.lane_id,
                        reason="retiring idle lane",
                        lane_id=lane.lane_id,
                        host=lane.host,
                        handoff=handoff,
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

    # Ensure all worktree removals precede branch deletions across the full plan.
    wt_removals = [a for a in actions if a.kind == ActionKind.REMOVE_WORKTREE]
    br_deletions = [a for a in actions if a.kind == ActionKind.DELETE_BRANCH]
    other = [
        a for a in actions if a.kind not in {ActionKind.REMOVE_WORKTREE, ActionKind.DELETE_BRANCH}
    ]
    return tuple([*wt_removals, *br_deletions, *other])


def _retire_resource_action(
    lane: LaneRecord,
    ref: ResourceRef,
    panes: dict[tuple[str, str], ObservedPane],
    branches: dict[tuple[str, str], ObservedBranch],
    worktrees: dict[tuple[str, str], ObservedWorktree],
    policy: WipPolicy,
) -> PlanAction | None:
    host = ref.host or lane.host
    action: PlanAction | None = None
    if ref.kind == ResourceKind.PANE:
        pane = panes.get((host, ref.id))
        if (
            pane is not None
            and pane.cwd is not None
            and is_within_agent_root(pane.cwd, policy.agent_root)
        ):
            action = PlanAction(
                kind=ActionKind.CLOSE_PANE,
                target=ref.id,
                reason=f"release pane for retired lane {lane.lane_id}",
                lane_id=lane.lane_id,
                host=host,
            )
    elif ref.kind == ResourceKind.WORKTREE and is_within_agent_root(ref.id, policy.agent_root):
        wt = worktrees.get((host, ref.id))
        if wt is not None and wt.clean and wt.unpushed_count == 0:
            action = PlanAction(
                kind=ActionKind.REMOVE_WORKTREE,
                target=ref.id,
                reason=f"release worktree for retired lane {lane.lane_id}",
                lane_id=lane.lane_id,
                host=host,
            )
    elif ref.kind == ResourceKind.BRANCH:
        br = branches.get((host, ref.id))
        if br is not None and br.clean and br.unpushed_count == 0:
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

    Writes a typed Handoff payload to Bus KV before releasing any resource.
    Refuses if `lane` owns open PRs or unpushed commits unless `hand_off_to` is provided.
    """
    validate_transition(lane.state, LaneState.RETIRED)

    prs = {pr.ref_id: pr for pr in observed.prs}
    panes = {(p.host, p.pane_id): p for p in observed.panes}
    branches = {(br.host, br.ref_id): br for br in observed.branches}
    worktrees = {(wt.host, wt.path): wt for wt in observed.worktrees}

    open_prs, unpushed = _lane_open_and_unpushed(lane, prs, branches, worktrees)
    if (open_prs or unpushed) and not hand_off_to:
        raise RetireRefusedError(
            f"cannot retire lane {lane.lane_id} with open PRs ({list(open_prs)}) or "
            f"unpushed work ({list(unpushed)}) without --hand-off-to"
        )

    handoff = Handoff(
        lane_id=lane.lane_id,
        summary=f"retiring lane {lane.lane_id}",
        hand_off_to=hand_off_to,
        open_prs=open_prs,
        unpushed_branches=unpushed,
    )
    actions: list[PlanAction] = [
        PlanAction(
            kind=ActionKind.WRITE_HANDOFF,
            target=lane.lane_id,
            reason=f"write handoff (owner={hand_off_to or 'none'}) before release",
            lane_id=lane.lane_id,
            host=lane.host,
            handoff=handoff,
        )
    ]
    for ref in lane.resources:
        action = _retire_resource_action(lane, ref, panes, branches, worktrees, policy)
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
