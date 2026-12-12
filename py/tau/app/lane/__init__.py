"""`tau lane observe` use case (TEP-0346): read-only observation, drift report, and `--adopt`."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from tau.contracts.git import GitWorkspace
from tau.contracts.harness import ScreenState
from tau.contracts.lane import (
    ActionKind,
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
from tau.contracts.lane_store import LaneStore
from tau.contracts.resource_registry import ResourceProvider
from tau.contracts.terminal import TerminalHost
from tau.domain.lane import is_within_agent_root, plan_tidy, reconcile


@dataclass(frozen=True, slots=True)
class ObserveDeps:
    """Ports and host metadata injected into `observe`."""

    hosts: tuple[TerminalHost, ...]
    git_workspace: GitWorkspace
    local_host: str
    classify_screen: Callable[[str], ScreenState]
    prs: tuple[ObservedPR, ...] = ()
    extra_providers: tuple[ResourceProvider, ...] = ()


@dataclass(frozen=True, slots=True)
class ObserveReport:
    """Output of `tau lane observe`."""

    lanes: tuple[LaneRecord, ...]
    observed: ObservedWorld
    reconcile: ReconcileResult
    adopted: tuple[LaneRecord, ...] = ()


@dataclass(frozen=True, slots=True)
class TidyReport:
    """Output of `tau lane tidy` (dry-run by default; executes only with --apply)."""

    actions: tuple[PlanAction, ...]
    applied: tuple[PlanAction, ...] = ()


def _observe_world(deps: ObserveDeps, policy: WipPolicy) -> ObservedWorld:
    panes: list[ObservedPane] = []
    seen_panes: set[tuple[str, str]] = set()
    for terminal_host in deps.hosts:
        for pane in terminal_host.list_panes():
            key = (pane.host, pane.pane_id)
            if key in seen_panes:
                continue
            seen_panes.add(key)
            screen = terminal_host.capture(pane.pane_id)
            classified = deps.classify_screen(screen)
            panes.append(
                ObservedPane(
                    pane_id=pane.pane_id,
                    host=pane.host,
                    cwd=pane.cwd,
                    label=pane.label,
                    command=pane.command,
                    screen_status=str(classified.status),
                    stuck_kind=classified.stuck_kind,
                    screen_snippet=classified.snippet,
                )
            )

    clones: list[ObservedClone] = []
    worktrees: list[ObservedWorktree] = []
    branches: list[ObservedBranch] = []
    for clone_path in deps.git_workspace.list_clones(policy.agent_root):
        repo_name = PurePosixPath(clone_path).name
        clones.append(ObservedClone(path=clone_path, repo=repo_name, host=deps.local_host))
        for wt in deps.git_workspace.list_worktrees(clone_path):
            worktrees.append(
                ObservedWorktree(
                    path=wt.path,
                    repo=wt.repo,
                    branch=wt.branch,
                    host=deps.local_host,
                    clean=wt.clean,
                    unpushed_count=wt.unpushed_count,
                )
            )
        for br in deps.git_workspace.list_branches(clone_path):
            branches.append(
                ObservedBranch(
                    repo=br.repo,
                    branch=br.branch,
                    host=deps.local_host,
                    unpushed_count=br.unpushed_count,
                )
            )

    extra: list[ResourceRef] = []
    for provider in deps.extra_providers:
        extra.extend(provider.list_actual())

    return ObservedWorld(
        panes=tuple(panes),
        clones=tuple(clones),
        worktrees=tuple(worktrees),
        branches=tuple(branches),
        prs=deps.prs,
        extra_resources=tuple(extra),
    )


def _owned_by_kind(recorded: tuple[LaneRecord, ...], kind: ResourceKind) -> set[tuple[str, str]]:
    return {
        (ref.host or lane.host, ref.id)
        for lane in recorded
        if lane.state != LaneState.RETIRED
        for ref in lane.resources
        if ref.kind == kind
    }


def _adopt_unowned(
    recorded: tuple[LaneRecord, ...],
    observed: ObservedWorld,
    store: LaneStore,
    policy: WipPolicy,
) -> tuple[LaneRecord, ...]:
    owned_worktrees = _owned_by_kind(recorded, ResourceKind.WORKTREE)
    owned_panes = _owned_by_kind(recorded, ResourceKind.PANE)
    owned_branches = _owned_by_kind(recorded, ResourceKind.BRANCH)
    panes_by_cwd: dict[tuple[str, str], list[ObservedPane]] = {}
    for pane in observed.panes:
        if (
            pane.cwd is not None
            and is_within_agent_root(pane.cwd, policy.agent_root)
            and (pane.host, pane.pane_id) not in owned_panes
        ):
            panes_by_cwd.setdefault((pane.host, pane.cwd), []).append(pane)

    adopted: list[LaneRecord] = []
    for wt in observed.worktrees:
        branch_ref = f"{wt.repo}:{wt.branch}" if wt.branch else None
        matching = panes_by_cwd.get((wt.host, wt.path), [])
        if (
            not is_within_agent_root(wt.path, policy.agent_root)
            or (wt.host, wt.path) in owned_worktrees
            or (branch_ref is not None and (wt.host, branch_ref) in owned_branches)
            or len(matching) != 1
        ):
            continue
        pane = matching[0]
        digest = hashlib.sha256(f"{wt.host}:{wt.path}".encode()).hexdigest()[:8]
        lane_id = f"adopted-{wt.host}-{PurePosixPath(wt.path).name}-{digest}"
        resources: list[ResourceRef] = [
            ResourceRef(kind=ResourceKind.PANE, id=pane.pane_id, host=pane.host),
            ResourceRef(kind=ResourceKind.WORKTREE, id=wt.path, host=wt.host),
        ]
        if branch_ref is not None:
            resources.append(ResourceRef(kind=ResourceKind.BRANCH, id=branch_ref, host=wt.host))
        record = LaneRecord(
            lane_id=lane_id,
            task=wt.branch or "adopted",
            repo=wt.repo,
            harness="unknown",
            host=wt.host,
            state=LaneState.ACTIVE,
            resources=tuple(resources),
        )
        if store.create_lane(record):
            adopted.append(record)
            owned_worktrees.add((wt.host, wt.path))
            owned_panes.add((pane.host, pane.pane_id))
            if branch_ref is not None:
                owned_branches.add((wt.host, branch_ref))
    return tuple(adopted)


def observe(
    store: LaneStore,
    deps: ObserveDeps,
    policy: WipPolicy,
    *,
    adopt: bool = False,
) -> ObserveReport:
    """Run `tau lane observe`, optionally performing the one-time `--adopt` pass."""
    recorded = store.list_lanes()
    observed = _observe_world(deps, policy)
    adopted: tuple[LaneRecord, ...] = ()
    if adopt:
        adopted = _adopt_unowned(recorded, observed, store, policy)
        if adopted:
            recorded = store.list_lanes()
    result = reconcile(recorded, observed, policy)
    return ObserveReport(lanes=recorded, observed=observed, reconcile=result, adopted=adopted)


def _apply_lane_state_action(
    action: PlanAction,
    store: LaneStore,
    expected_by_lane: dict[str, LaneRecord],
) -> bool:
    if action.lane_id is None or action.lane_id not in expected_by_lane:
        return False
    expected = expected_by_lane[action.lane_id]
    updated: LaneRecord | None = None
    if action.kind == ActionKind.WRITE_HANDOFF:
        updated = LaneRecord(
            lane_id=expected.lane_id,
            task=expected.task,
            repo=expected.repo,
            harness=expected.harness,
            host=expected.host,
            state=expected.state,
            resources=expected.resources,
            waiting_on=expected.waiting_on,
            handoff=action.handoff,
        )
    elif action.kind == ActionKind.RETIRE_LANE:
        updated = LaneRecord(
            lane_id=expected.lane_id,
            task=expected.task,
            repo=expected.repo,
            harness=expected.harness,
            host=expected.host,
            state=LaneState.RETIRED,
            resources=expected.resources,
            waiting_on=None,
            handoff=expected.handoff,
        )
    if updated is None or not store.update_lane_if(expected, updated):
        expected_by_lane.pop(action.lane_id, None)
        return False
    expected_by_lane[action.lane_id] = updated
    return True


@dataclass(slots=True)
class _ApplyState:
    clones_by_repo: dict[str, str]
    worktree_repos: dict[str, str]
    hosts_by_id: dict[str, TerminalHost]
    expected_by_lane: dict[str, LaneRecord]


def _apply_action(
    action: PlanAction,
    store: LaneStore,
    deps: ObserveDeps,
    state: _ApplyState,
) -> bool:
    applied = False
    if action.kind == ActionKind.DELETE_BRANCH:
        repo, branch = action.target.split(":", 1)
        if repo in state.clones_by_repo:
            deps.git_workspace.delete_branch(state.clones_by_repo[repo], branch)
            applied = True
    elif action.kind == ActionKind.REMOVE_WORKTREE:
        repo = state.worktree_repos.get(action.target)
        if repo is not None and repo in state.clones_by_repo:
            deps.git_workspace.remove_worktree(state.clones_by_repo[repo], action.target)
            applied = True
    elif action.kind == ActionKind.CLOSE_PANE and action.host in state.hosts_by_id:
        state.hosts_by_id[action.host].close_pane(action.target)
        applied = True
    elif action.kind in {ActionKind.WRITE_HANDOFF, ActionKind.RETIRE_LANE}:
        applied = _apply_lane_state_action(action, store, state.expected_by_lane)
    return applied


def tidy(
    store: LaneStore,
    deps: ObserveDeps,
    policy: WipPolicy,
    *,
    apply: bool = False,
) -> TidyReport:
    """Plan safe cleanup (REQ-2 dry-run by default); execute the exact plan when `apply=True`."""
    recorded = store.list_lanes()
    observed = _observe_world(deps, policy)
    actions = plan_tidy(recorded, observed, policy)
    if not apply:
        return TidyReport(actions=actions, applied=())

    state = _ApplyState(
        clones_by_repo={c.repo: c.path for c in observed.clones},
        worktree_repos={wt.path: wt.repo for wt in observed.worktrees},
        hosts_by_id={h.host: h for h in deps.hosts},
        expected_by_lane={lane.lane_id: lane for lane in recorded},
    )
    applied: list[PlanAction] = []
    for action in actions:
        if _apply_action(action, store, deps, state):
            applied.append(action)
    return TidyReport(actions=actions, applied=tuple(applied))
