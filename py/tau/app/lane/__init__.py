"""`tau lane observe` use case (TEP-346): read-only observation, drift report, and `--adopt`."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from tau.contracts.git import GitWorkspace
from tau.contracts.harness import Harness, ScreenState
from tau.contracts.lane import (
    ActionKind,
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
from tau.contracts.lane_store import LaneStore
from tau.contracts.pr import Pulls
from tau.contracts.resource_registry import ResourceProvider
from tau.contracts.terminal import TerminalHost
from tau.domain.lane import (
    evaluate_wip_cap,
    is_within_agent_root,
    plan_retire,
    plan_tidy,
    reconcile,
)


@dataclass(frozen=True, slots=True)
class ObserveDeps:
    """Ports and host metadata injected into lane actions."""

    hosts: tuple[TerminalHost, ...]
    git_workspace: GitWorkspace
    local_host: str
    classify_screen: Callable[[str], ScreenState]
    prs: tuple[ObservedPR, ...] = ()
    pulls_for_repo: Callable[[str | None], Pulls] | None = None
    repo: str | None = None
    repo_label: str = ""
    extra_providers: tuple[ResourceProvider, ...] = ()
    harnesses: tuple[Harness, ...] = ()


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


def _resolve_recorded_prs(
    recorded: tuple[LaneRecord, ...],
    repo_label: str,
    forge: Pulls,
    pulls_for_repo: Callable[[str | None], Pulls],
    seen_pr_refs: set[str],
) -> list[ObservedPR]:
    resolved: list[ObservedPR] = []
    for lane in recorded:
        if lane.state == LaneState.RETIRED:
            continue
        for ref in lane.resources:
            if ref.kind != ResourceKind.PR or ref.id in seen_pr_refs or "#" not in ref.id:
                continue
            pr_repo, raw_num = ref.id.rsplit("#", 1)
            if not raw_num.isdigit():
                continue
            pr_forge = (
                pulls_for_repo(pr_repo)
                if "/" in pr_repo
                else (forge if pr_repo == repo_label else None)
            )
            if pr_forge is None:
                continue
            details = pr_forge.view_pr(int(raw_num))
            resolved.append(
                ObservedPR(
                    repo=pr_repo,
                    number=int(raw_num),
                    branch=details.head_ref_name,
                    state=details.state.lower(),
                    awaiting_human_review=False,
                )
            )
            seen_pr_refs.add(ref.id)
    return resolved


def _observe_prs(deps: ObserveDeps, recorded: tuple[LaneRecord, ...]) -> tuple[ObservedPR, ...]:
    if deps.pulls_for_repo is None:
        return deps.prs
    forge = deps.pulls_for_repo(deps.repo)
    open_prs_list: list[ObservedPR] = list(deps.prs)
    for pr in forge.open_prs():
        awaiting = False
        if not pr.draft:
            details = forge.view_pr(pr.number)
            awaiting = details.review_decision != "APPROVED"
        open_prs_list.append(
            ObservedPR(
                repo=deps.repo_label,
                number=pr.number,
                branch=pr.head,
                state="open",
                awaiting_human_review=awaiting,
            )
        )
    seen_pr_refs = {pr.ref_id for pr in open_prs_list}
    open_prs_list.extend(
        _resolve_recorded_prs(recorded, deps.repo_label, forge, deps.pulls_for_repo, seen_pr_refs)
    )
    return tuple(open_prs_list)


def _observe_world(
    deps: ObserveDeps, policy: WipPolicy, recorded: tuple[LaneRecord, ...] = ()
) -> ObservedWorld:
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
        prs=_observe_prs(deps, recorded),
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
    observed = _observe_world(deps, policy, recorded)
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
    observed = _observe_world(deps, policy, recorded)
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


@dataclass(frozen=True, slots=True)
class LifecycleReport:
    """Output of `provision`, `retire`, `recycle`, or `control` (dry-run by default)."""

    verb: str
    lane_id: str
    steps: tuple[str, ...]
    applied: bool = False
    record: LaneRecord | None = None


def _slugify(text: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in text).strip("-")
    return cleaned[:32] or "lane"


def _find_harness(deps: ObserveDeps, kind: str) -> Harness:
    for h in deps.harnesses:
        if h.kind == kind:
            return h
    raise ValueError(f"unknown harness: {kind!r}")


@dataclass(frozen=True, slots=True)
class ProvisionRequest:
    """Parameters for provisioning a new lane."""

    task: str
    repo: str
    harness: str
    name: str | None = None
    non_review: bool = False
    carried_handoff: Handoff | None = None


def _validate_provision(
    store: LaneStore, deps: ObserveDeps, policy: WipPolicy, req: ProvisionRequest
) -> tuple[Harness, TerminalHost, str, str, str, str]:
    harness_port = _find_harness(deps, req.harness)
    if not deps.hosts:
        raise ValueError("no terminal host configured for provision")
    target_host = deps.hosts[0]
    if target_host.host != deps.local_host:
        raise ValueError(
            f"target host {target_host.host!r} != git workspace host {deps.local_host!r}"
        )
    awaiting, over_cap = evaluate_wip_cap(ObservedWorld(prs=deps.prs), policy)
    if over_cap and not req.non_review:
        raise ValueError(
            f"review WIP cap reached ({awaiting}/{policy.max_awaiting_review}); "
            "pass --non-review for work that adds no review load"
        )
    lane_id = req.name or f"{req.repo}-{_slugify(req.task)}"
    if store.get_lane(lane_id) is not None:
        raise ValueError(f"lane {lane_id!r} already exists")
    clone_path = str(PurePosixPath(policy.agent_root) / req.repo)
    worktree_path = str(PurePosixPath(policy.agent_root) / f"{req.repo}.{lane_id}")
    branch = f"lane/{lane_id}"
    if not is_within_agent_root(clone_path, policy.agent_root) or not is_within_agent_root(
        worktree_path, policy.agent_root
    ):
        raise ValueError(f"provision path escapes configured agent_root {policy.agent_root!r}")
    return harness_port, target_host, lane_id, clone_path, worktree_path, branch


def provision(
    store: LaneStore,
    deps: ObserveDeps,
    policy: WipPolicy,
    req: ProvisionRequest,
    *,
    apply: bool = False,
) -> LifecycleReport:
    """Plan or provision a new lane (worktree, branch, pane, Bus KV; REQ-2/3/7)."""
    harness_port, target_host, lane_id, clone_path, worktree_path, branch = _validate_provision(
        store, deps, policy, req
    )
    cmd = harness_port.build_launch_cmd(req.task, worktree_path)
    steps = (
        f"add_worktree: {worktree_path} (branch {branch} in {clone_path})",
        f"open_pane: {' '.join(cmd)} on {target_host.host} (label={lane_id})",
        f"record_lane: {lane_id} in Bus KV",
    )
    if not apply:
        return LifecycleReport(verb="provision", lane_id=lane_id, steps=steps, applied=False)

    deps.git_workspace.add_worktree(clone_path, worktree_path, branch)
    try:
        pane_id = target_host.open_pane(cmd, worktree_path, lane_id)
    except Exception as err:
        if getattr(err, "closed", True):
            deps.git_workspace.remove_worktree(clone_path, worktree_path)
            deps.git_workspace.delete_branch(clone_path, branch)
        raise

    record = LaneRecord(
        lane_id=lane_id,
        task=req.task,
        repo=req.repo,
        harness=req.harness,
        host=target_host.host,
        state=LaneState.ACTIVE,
        resources=(
            ResourceRef(kind=ResourceKind.PANE, id=pane_id, host=target_host.host),
            ResourceRef(kind=ResourceKind.WORKTREE, id=worktree_path, host=deps.local_host),
            ResourceRef(kind=ResourceKind.BRANCH, id=f"{req.repo}:{branch}", host=deps.local_host),
        ),
        handoff=req.carried_handoff,
    )
    if not store.create_lane(record):
        target_host.close_pane(pane_id)
        deps.git_workspace.remove_worktree(clone_path, worktree_path)
        deps.git_workspace.delete_branch(clone_path, branch)
        raise ValueError(f"lane {lane_id!r} already exists or resource claim conflicts")
    return LifecycleReport(
        verb="provision", lane_id=lane_id, steps=steps, applied=True, record=record
    )


def retire(
    store: LaneStore,
    deps: ObserveDeps,
    policy: WipPolicy,
    *,
    lane_id: str,
    hand_off_to: str | None = None,
    apply: bool = False,
) -> LifecycleReport:
    """Plan or execute resumable handoff-first retirement of `lane_id` (REQ-2, REQ-5)."""
    lane = store.get_lane(lane_id)
    if lane is None:
        raise ValueError(f"lane not found: {lane_id!r}")
    observed = _observe_world(deps, policy, (lane,))
    actions = plan_retire(lane, observed, policy, hand_off_to=hand_off_to)
    steps = tuple(f"{a.kind}: {a.target} ({a.reason})" for a in actions)
    if not apply:
        return LifecycleReport(verb="retire", lane_id=lane_id, steps=steps, applied=False)

    # REQ-5: persist handoff FIRST via CAS while retaining ownership claims during release.
    handoff_action = actions[0]
    with_handoff = LaneRecord(
        lane_id=lane.lane_id,
        task=lane.task,
        repo=lane.repo,
        harness=lane.harness,
        host=lane.host,
        state=lane.state,
        resources=lane.resources,
        waiting_on=lane.waiting_on,
        handoff=handoff_action.handoff,
    )
    if not store.update_lane_if(lane, with_handoff):
        raise RuntimeError(f"lane {lane_id!r} changed concurrently; no resources released")

    state = _ApplyState(
        clones_by_repo={c.repo: c.path for c in observed.clones},
        worktree_repos={wt.path: wt.repo for wt in observed.worktrees},
        hosts_by_id={h.host: h for h in deps.hosts},
        expected_by_lane={lane.lane_id: with_handoff},
    )
    for action in actions[1:-1]:
        _apply_action(action, store, deps, state)
    retired_record = LaneRecord(
        lane_id=with_handoff.lane_id,
        task=with_handoff.task,
        repo=with_handoff.repo,
        harness=with_handoff.harness,
        host=with_handoff.host,
        state=LaneState.RETIRED,
        resources=with_handoff.resources,
        waiting_on=None,
        handoff=with_handoff.handoff,
    )
    if not store.update_lane_if(with_handoff, retired_record):
        raise RuntimeError(f"lane {lane_id!r} changed during release; retirement not finalized")
    return LifecycleReport(
        verb="retire",
        lane_id=lane_id,
        steps=steps,
        applied=True,
        record=retired_record,
    )


def recycle(
    store: LaneStore,
    deps: ObserveDeps,
    policy: WipPolicy,
    *,
    lane_id: str,
    apply: bool = False,
) -> LifecycleReport:
    """Validate replacement, retire with handoff (or resume), and provision a fresh pane."""
    lane = store.get_lane(lane_id)
    if lane is None:
        raise ValueError(f"lane not found: {lane_id!r}")
    new_id = f"{lane_id}-r"
    req = ProvisionRequest(task=lane.task, repo=lane.repo, harness=lane.harness, name=new_id)
    _validate_provision(store, deps, policy, req)

    retire_rep = retire(store, deps, policy, lane_id=lane_id, hand_off_to=new_id, apply=apply)
    carried = retire_rep.record.handoff if retire_rep.record is not None else None
    prov_req = ProvisionRequest(
        task=lane.task,
        repo=lane.repo,
        harness=lane.harness,
        name=new_id,
        carried_handoff=carried,
    )
    prov_rep = provision(store, deps, policy, prov_req, apply=apply)
    return LifecycleReport(
        verb="recycle",
        lane_id=new_id,
        steps=(*retire_rep.steps, *prov_rep.steps),
        applied=apply,
        record=prov_rep.record,
    )


def _lane_pane_host(
    lane: LaneRecord, deps: ObserveDeps, policy: WipPolicy
) -> tuple[str, TerminalHost]:
    hosts_by_id = {h.host: h for h in deps.hosts}
    for ref in lane.resources:
        if ref.kind != ResourceKind.PANE:
            continue
        host = hosts_by_id.get(ref.host or lane.host)
        if host is None:
            continue
        pane = next((p for p in host.list_panes() if p.pane_id == ref.id), None)
        if pane is None:
            continue
        if pane.cwd is None or not is_within_agent_root(pane.cwd, policy.agent_root):
            raise ValueError(f"pane {ref.id!r} cwd {pane.cwd!r} escapes {policy.agent_root!r}")
        return ref.id, host
    raise ValueError(f"no reachable in-root pane found for lane {lane.lane_id!r}")


def _resolve_control_key(
    lane: LaneRecord, pane_id: str, host: TerminalHost, deps: ObserveDeps
) -> str:
    classified = deps.classify_screen(host.capture(pane_id))
    answer = _find_harness(deps, lane.harness).prompt_answer(classified.stuck_kind or "")
    if answer is None:
        raise ValueError(f"no known prompt answer for screen state {classified.stuck_kind!r}")
    return answer


def _apply_control_mode(
    lane: LaneRecord,
    target: tuple[str, TerminalHost],
    deps: ObserveDeps,
    *,
    mode: str,
    text: str | None,
    apply: bool,
) -> tuple[str, ...]:
    pane_id, host = target
    if mode == "pause":
        if apply:
            host.send_key(pane_id, "ctrl+c")
        return (f"send_key: ctrl+c to {pane_id} on {host.host}",)
    if mode == "answer":
        answer = _resolve_control_key(lane, pane_id, host, deps)
        if apply:
            host.send_key(pane_id, answer)
        return (f"send_key: {answer} to {pane_id} on {host.host}",)
    if mode == "send":
        if not text:
            raise ValueError("--send requires non-empty text")
        if apply:
            host.send(pane_id, text)
            host.send_key(pane_id, "enter")
        return (f"send: {text!r} + enter to {pane_id} on {host.host}",)
    raise ValueError(f"unknown control mode: {mode!r}")


@dataclass(frozen=True, slots=True)
class ControlRequest:
    """Parameters for sending a control action to a lane's pane."""

    lane_id: str
    mode: str
    text: str | None = None


def control(
    store: LaneStore,
    deps: ObserveDeps,
    policy: WipPolicy,
    req: ControlRequest,
    *,
    apply: bool = False,
) -> LifecycleReport:
    """Plan or send a control action (`pause`, `answer`, `send`) to a lane's pane."""
    lane = store.get_lane(req.lane_id)
    if lane is None:
        raise ValueError(f"lane not found: {req.lane_id!r}")
    if lane.state == LaneState.RETIRED:
        raise ValueError(f"lane {lane.lane_id!r} is retired; control refused")
    target = _lane_pane_host(lane, deps, policy)
    steps = _apply_control_mode(lane, target, deps, mode=req.mode, text=req.text, apply=apply)
    return LifecycleReport(verb="control", lane_id=req.lane_id, steps=steps, applied=apply)
