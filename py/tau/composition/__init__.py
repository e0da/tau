"""The composition root (TEP-0004): one provider per port, named for it, with its default driver.

`actions.py` is generated from `app/`: each action, bound to these providers. A provider that
returns an async context manager is entered with `async with` around the action.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from pathlib import Path

from tau.adapters.bus.nats import BusSettings, connect
from tau.adapters.bus_server.nats import NatsBusServer
from tau.adapters.config import codex_home, config, subprocess_env
from tau.adapters.gh_app import app_token
from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.gh_pr_review import GhPrReviews
from tau.adapters.git.cli import CliGit
from tau.adapters.git.workspace import CliGitWorkspace
from tau.adapters.harness import ALL_HARNESSES, classify_any_screen
from tau.adapters.import_graph.grimp import GrimpImportGraph
from tau.adapters.issue_label import declarations, read_issue_body, read_plan
from tau.adapters.lane_store.bus import BusLaneStore
from tau.adapters.process.subprocess import SubprocessProcess
from tau.adapters.quota_source.local import LocalQuotaSource
from tau.adapters.source_tree.fs import FsSourceTree
from tau.adapters.terminal.rex import RexTerminal, RexTerminalHost
from tau.adapters.usage_store.jsonl import JsonlUsageStore
from tau.app.lane import (
    ControlRequest,
    LifecycleReport,
    ObserveDeps,
    ObserveReport,
    ProvisionRequest,
    TidyReport,
)
from tau.app.lane import control as lane_control_action
from tau.app.lane import observe as lane_observe_action
from tau.app.lane import provision as lane_provision_action
from tau.app.lane import recycle as lane_recycle_action
from tau.app.lane import retire as lane_retire_action
from tau.app.lane import tidy as lane_tidy_action
from tau.app.pr.review import ReviewPorts
from tau.contracts.bus import Bus, BusError
from tau.contracts.bus_server import BusServer, ServerSettings
from tau.contracts.forge import Forge, IssueLabel
from tau.contracts.git import Git
from tau.contracts.import_graph import ImportGraph
from tau.contracts.lane import LaneState, ObservedPR, ResourceKind, WipPolicy
from tau.contracts.pr import PRCreator, Pulls, ReviewContext, Thread
from tau.contracts.process import Process
from tau.contracts.quota_source import QuotaSource
from tau.contracts.source_tree import SourceTree
from tau.contracts.terminal import Terminal
from tau.contracts.usage_store import UsageStore
from tau.domain.bus import validate_retention


def bus_settings() -> BusSettings:
    """This machine's way onto the bus (URL, user, leaf domain), from config."""
    domain = config.get("bus.domain")
    if not domain:
        raise BusError("bus.domain is not set (TAU_BUS_DOMAIN): this machine's NATS leaf domain")
    max_bytes, max_msgs = int(config.get("bus.max_bytes")), int(config.get("bus.max_msgs"))
    validate_retention(max_bytes=max_bytes, max_msgs=max_msgs)
    return BusSettings(
        url=config.get("bus.url"),
        user=config.get("bus.user"),
        password=config.get("bus.password"),
        domain=domain,
        hub_domain=config.get("bus.hub_domain"),
        max_bytes=max_bytes,
        max_msgs=max_msgs,
    )


def bus_server_settings() -> ServerSettings:
    """What this host's bus servers are planned from, from config."""
    return ServerSettings(
        domain=config.get("bus.domain"),
        hub_domain=config.get("bus.hub_domain"),
        url=config.get("bus.url"),
        hub_url=config.get("bus.hub_url"),
        hub_leaf_listen=config.get("bus.hub_leaf_listen"),
        store_dir=config.get("bus.store_dir"),
    )


def bus_server() -> BusServer:
    return NatsBusServer()


def bus() -> AbstractAsyncContextManager[Bus]:
    return connect(bus_settings())


def process() -> Process:
    return SubprocessProcess(subprocess_env)


def forge() -> Forge:
    return SubprocessGh()


def issue_body(path: Path) -> str:
    return read_issue_body(path)


def issue_label_read_plan(path: Path) -> dict[str, object]:
    return read_plan(path)


def issue_label_declarations() -> tuple[IssueLabel, ...]:
    return declarations()


def pulls(*, repo: str | None = None) -> Pulls:
    return SubprocessGh(repo=repo)


def pr_creator(*, repo: str | None = None) -> PRCreator:
    return SubprocessGh(repo=repo)


def pr_wip_cap() -> int:
    return config.get("pr.wip_cap")


def thread() -> Thread:
    return SubprocessGh()


def review_context() -> ReviewContext:
    return SubprocessGh()


def source_tree() -> SourceTree:
    return FsSourceTree()


def import_graph() -> ImportGraph:
    return GrimpImportGraph()


def git() -> Git:
    return CliGit(process(), Path.cwd())


def terminal() -> Terminal:
    return RexTerminal(config.get("rex.block"), process())


def quota_source() -> QuotaSource:
    return LocalQuotaSource(Path.home(), codex_home())


def usage_store() -> UsageStore:
    return JsonlUsageStore(config.get("paths.data_dir") / "usage/samples.jsonl")


def _resolve_recorded_prs(
    store: BusLaneStore,
    repo_label: str,
    forge: Pulls,
    seen_pr_refs: set[str],
) -> list[ObservedPR]:
    resolved: list[ObservedPR] = []
    for lane in store.list_lanes():
        if lane.state == LaneState.RETIRED:
            continue
        for ref in lane.resources:
            if ref.kind != ResourceKind.PR or ref.id in seen_pr_refs or "#" not in ref.id:
                continue
            pr_repo, raw_num = ref.id.rsplit("#", 1)
            if not raw_num.isdigit():
                continue
            pr_forge = (
                pulls(repo=pr_repo)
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
                    branch=str(details.get("headRefName", "")),
                    state=str(details.get("state", "OPEN")).lower(),
                    awaiting_human_review=False,
                )
            )
            seen_pr_refs.add(ref.id)
    return resolved


def _lane_context(
    *,
    hosts: tuple[str, ...] = ("local",),
    agent_root: str = "~/src/agents",
    repo: str | None = None,
) -> tuple[BusLaneStore, ObserveDeps, WipPolicy]:
    proc = process()
    local_host = RexTerminalHost("local", proc).host
    resolved_root = str(Path(agent_root).expanduser().resolve())
    policy = WipPolicy(agent_root=resolved_root, max_awaiting_review=pr_wip_cap())
    terminal_hosts = tuple(RexTerminalHost(h, proc) for h in hosts)
    git_ws = CliGitWorkspace(proc, resolved_root)
    repo_label = repo.split("/")[-1] if repo else Path.cwd().name
    forge = pulls(repo=repo)
    open_prs_list: list[ObservedPR] = []
    for pr in forge.open_prs():
        awaiting = False
        if not pr.draft:
            details = forge.view_pr(pr.number)
            awaiting = str(details.get("reviewDecision", "")) != "APPROVED"
        open_prs_list.append(
            ObservedPR(
                repo=repo_label,
                number=pr.number,
                branch=pr.head,
                state="open",
                awaiting_human_review=awaiting,
            )
        )
    store = BusLaneStore(bus)
    seen_pr_refs = {pr.ref_id for pr in open_prs_list}
    open_prs_list.extend(_resolve_recorded_prs(store, repo_label, forge, seen_pr_refs))
    deps = ObserveDeps(
        hosts=terminal_hosts,
        git_workspace=git_ws,
        local_host=local_host,
        classify_screen=classify_any_screen,
        prs=tuple(open_prs_list),
        harnesses=ALL_HARNESSES,
    )
    return store, deps, policy


def lane_observe(
    *,
    hosts: tuple[str, ...] = ("local",),
    agent_root: str = "~/src/agents",
    adopt: bool = False,
    repo: str | None = None,
) -> ObserveReport:
    """Wire BusLaneStore, RexTerminalHost(s), CliGitWorkspace, Pulls, and run `tau lane observe`."""
    store, deps, policy = _lane_context(hosts=hosts, agent_root=agent_root, repo=repo)
    return lane_observe_action(store, deps, policy, adopt=adopt)


def lane_tidy(
    *,
    hosts: tuple[str, ...] = ("local",),
    agent_root: str = "~/src/agents",
    apply: bool = False,
    repo: str | None = None,
) -> TidyReport:
    """Wire lane ports and run `tau lane tidy` (dry-run by default; executes with `apply=True`)."""
    store, deps, policy = _lane_context(hosts=hosts, agent_root=agent_root, repo=repo)
    return lane_tidy_action(store, deps, policy, apply=apply)


def _resolve_forge_repo(agent_root: str, repo_name: str) -> str:
    if "/" in repo_name:
        return repo_name
    clone_dir = Path(agent_root).expanduser().resolve() / repo_name
    if not clone_dir.is_dir():
        raise ValueError(f"cannot resolve forge repo for {repo_name!r}: {clone_dir} not found")
    res = process().run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        cwd=clone_dir,
    )
    resolved = res.stdout.decode().strip() if res.status == 0 else ""
    if "/" not in resolved:
        raise ValueError(
            f"cannot resolve GitHub repo (owner/repo) for {repo_name!r} in {clone_dir}"
        )
    return resolved


def lane_provision(
    req: ProvisionRequest,
    *,
    hosts: tuple[str, ...] = ("local",),
    agent_root: str = "~/src/agents",
    apply: bool = False,
) -> LifecycleReport:
    """Wire lane ports and run `tau lane provision`."""
    forge_repo = _resolve_forge_repo(agent_root, req.repo)
    store, deps, policy = _lane_context(hosts=hosts, agent_root=agent_root, repo=forge_repo)
    return lane_provision_action(store, deps, policy, req, apply=apply)


def lane_retire(
    *,
    lane_id: str,
    hand_off_to: str | None = None,
    hosts: tuple[str, ...] = ("local",),
    agent_root: str = "~/src/agents",
    apply: bool = False,
) -> LifecycleReport:
    """Wire lane ports and run `tau lane retire`."""
    store, deps, policy = _lane_context(hosts=hosts, agent_root=agent_root)
    return lane_retire_action(
        store, deps, policy, lane_id=lane_id, hand_off_to=hand_off_to, apply=apply
    )


def lane_recycle(
    *,
    lane_id: str,
    hosts: tuple[str, ...] = ("local",),
    agent_root: str = "~/src/agents",
    apply: bool = False,
) -> LifecycleReport:
    """Wire lane ports and run `tau lane recycle`."""
    store = BusLaneStore(bus)
    existing = store.get_lane(lane_id)
    if existing is None:
        raise ValueError(f"lane not found: {lane_id!r}")
    forge_repo = _resolve_forge_repo(agent_root, existing.repo)
    store, deps, policy = _lane_context(hosts=hosts, agent_root=agent_root, repo=forge_repo)
    return lane_recycle_action(store, deps, policy, lane_id=lane_id, apply=apply)


def lane_control(
    *,
    lane_id: str,
    mode: str,
    text: str | None = None,
    hosts: tuple[str, ...] = ("local",),
    agent_root: str = "~/src/agents",
    apply: bool = False,
) -> LifecycleReport:
    """Wire lane ports and run `tau lane control`."""
    store, deps, policy = _lane_context(hosts=hosts, agent_root=agent_root)
    return lane_control_action(
        store, deps, policy, ControlRequest(lane_id=lane_id, mode=mode, text=text), apply=apply
    )


def pr_review_ports() -> ReviewPorts:
    """Wire production review-App token and GitHub review poster ports."""
    return ReviewPorts(reviews=GhPrReviews(), token=app_token)
