"""`tau lane observe` use case (TEP-0346): read-only observation, drift report, and `--adopt`."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from tau.contracts.git import GitWorkspace
from tau.contracts.harness import ScreenState
from tau.contracts.lane import (
    LaneRecord,
    LaneState,
    ObservedBranch,
    ObservedClone,
    ObservedPane,
    ObservedPR,
    ObservedWorktree,
    ObservedWorld,
    ReconcileResult,
    ResourceKind,
    ResourceRef,
    WipPolicy,
)
from tau.contracts.lane_store import LaneStore
from tau.contracts.resource_registry import ResourceProvider
from tau.contracts.terminal import TerminalHost
from tau.domain.lane import is_within_agent_root, reconcile


@dataclass(frozen=True, slots=True)
class ObserveDeps:
    """Ports and host metadata injected into `observe_world` / `run_observe`."""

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


def observe_world(deps: ObserveDeps, policy: WipPolicy) -> ObservedWorld:
    """Collect an immutable ObservedWorld snapshot across terminal hosts, git, and overlays."""
    panes: list[ObservedPane] = []
    for terminal_host in deps.hosts:
        for pane in terminal_host.list_panes():
            screen = terminal_host.capture(pane.pane_id)
            classified = deps.classify_screen(screen)
            panes.append(
                ObservedPane(
                    pane_id=pane.pane_id,
                    host=pane.host,
                    cwd=pane.cwd,
                    label=pane.label,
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


def adopt_unowned(
    recorded: tuple[LaneRecord, ...],
    observed: ObservedWorld,
    store: LaneStore,
    policy: WipPolicy,
) -> tuple[LaneRecord, ...]:
    """One-time adoption pass (D3): adopt unambiguous in-root pane+worktree pairs."""
    owned_worktrees = {
        (ref.host or lane.host, ref.id)
        for lane in recorded
        if lane.state != LaneState.RETIRED
        for ref in lane.resources
        if ref.kind == ResourceKind.WORKTREE
    }
    owned_panes = {
        (ref.host or lane.host, ref.id)
        for lane in recorded
        if lane.state != LaneState.RETIRED
        for ref in lane.resources
        if ref.kind == ResourceKind.PANE
    }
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
        if not is_within_agent_root(wt.path, policy.agent_root):
            continue
        if (wt.host, wt.path) in owned_worktrees:
            continue
        matching_panes = panes_by_cwd.get((wt.host, wt.path), [])
        if len(matching_panes) != 1:
            continue
        pane = matching_panes[0]
        lane_id = f"adopted-{PurePosixPath(wt.path).name}"
        resources: list[ResourceRef] = [
            ResourceRef(kind=ResourceKind.PANE, id=pane.pane_id, host=pane.host),
            ResourceRef(kind=ResourceKind.WORKTREE, id=wt.path, host=wt.host),
        ]
        if wt.branch:
            resources.append(
                ResourceRef(kind=ResourceKind.BRANCH, id=f"{wt.repo}:{wt.branch}", host=wt.host)
            )
        record = LaneRecord(
            lane_id=lane_id,
            task=wt.branch or "adopted",
            repo=wt.repo,
            harness="unknown",
            host=wt.host,
            state=LaneState.ACTIVE,
            resources=tuple(resources),
        )
        store.put_lane(record)
        adopted.append(record)
    return tuple(adopted)


def run_observe(
    store: LaneStore,
    deps: ObserveDeps,
    policy: WipPolicy,
    *,
    adopt: bool = False,
) -> ObserveReport:
    """Run `tau lane observe`, optionally performing the one-time `--adopt` pass."""
    recorded = store.list_lanes()
    observed = observe_world(deps, policy)
    adopted: tuple[LaneRecord, ...] = ()
    if adopt:
        adopted = adopt_unowned(recorded, observed, store, policy)
        if adopted:
            recorded = store.list_lanes()
    result = reconcile(recorded, observed, policy)
    return ObserveReport(lanes=recorded, observed=observed, reconcile=result, adopted=adopted)


def format_observe_text(report: ObserveReport) -> str:
    """Format an ObserveReport as human-readable text."""
    lines = [
        f"Lanes: {len(report.lanes)} | Drifts: {len(report.reconcile.drifts)} | "
        f"Review queue: {report.reconcile.awaiting_human_review}/{report.reconcile.wip_cap}"
    ]
    if report.adopted:
        lines.append(f"Adopted: {', '.join(r.lane_id for r in report.adopted)}")
    for lane in report.lanes:
        lines.append(f"  lane {lane.lane_id} [{lane.state}] host={lane.host} repo={lane.repo}")
    for drift in report.reconcile.drifts:
        snippet = f" | {drift.screen_snippet}" if drift.screen_snippet else ""
        lines.append(f"  drift {drift.kind}: {drift.target} — {drift.detail}{snippet}")
    return "\n".join(lines)


def format_observe_json(report: ObserveReport) -> str:
    """Format an ObserveReport as canonical JSON (`--json`)."""
    payload = {
        "lanes": [
            {
                "lane_id": lane.lane_id,
                "task": lane.task,
                "repo": lane.repo,
                "harness": lane.harness,
                "host": lane.host,
                "state": str(lane.state),
            }
            for lane in report.lanes
        ],
        "adopted": [lane.lane_id for lane in report.adopted],
        "awaiting_human_review": report.reconcile.awaiting_human_review,
        "wip_cap": report.reconcile.wip_cap,
        "drifts": [
            {
                "kind": str(d.kind),
                "target": d.target,
                "detail": d.detail,
                "lane_id": d.lane_id,
                "unpushed_count": d.unpushed_count,
                "clean": d.clean,
                "screen_snippet": d.screen_snippet,
            }
            for d in report.reconcile.drifts
        ],
    }
    return json.dumps(payload, indent=2, sort_keys=True)
