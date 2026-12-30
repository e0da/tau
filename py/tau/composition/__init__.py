"""The composition root (TEP-4): one provider per port, named for it, with its default driver.

`actions.py` is generated from `app/`: each action, bound to these providers. A provider that
returns an async context manager is entered with `async with` around the action.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path

from tau.adapters.assurance_ledger_jsonl import JsonlAssuranceLedger
from tau.adapters.bus.nats import BusSettings, connect
from tau.adapters.bus_server.nats import NatsBusServer
from tau.adapters.cache.content_hash_fs import FsContentHashCache
from tau.adapters.classification_telemetry.fs import (
    DEFAULT_TELEMETRY_CONFIG,
)
from tau.adapters.classification_telemetry.fs import (
    load_telemetry_config as _load_telemetry_config,
)
from tau.adapters.classification_telemetry.journal import (
    JournalClassificationTelemetry,
)
from tau.adapters.classifier.cue_loader import (
    CueValidationError as CueValidationError,
)
from tau.adapters.classifier.cue_loader import (
    LoadedLadderConfig,
)
from tau.adapters.classifier.cue_loader import (
    load_ladder_config as _load_ladder_config,
)
from tau.adapters.classifier.cue_loader import (
    load_task_bundle as _load_task_bundle,
)
from tau.adapters.classifier.cue_loader import (
    load_task_spec as _load_task_spec,
)
from tau.adapters.classifier.onejev import OneJevClassifierAdapter
from tau.adapters.config import codex_home, config, subprocess_env
from tau.adapters.deck_journal import JournalDeckStore
from tau.adapters.devserver_http import HttpDevServerFetcher
from tau.adapters.gate_runner.local import LocalGateRunner
from tau.adapters.gh_pr import SubprocessGh, origin_repo_slug
from tau.adapters.gh_pr_review import GhPrReviews
from tau.adapters.git.cli import CliGit
from tau.adapters.git.workspace import CliGitWorkspace
from tau.adapters.harness import ALL_HARNESSES, classify_any_screen, get_harness
from tau.adapters.host.ansible import AnsibleHostDriver
from tau.adapters.import_graph.grimp import GrimpImportGraph
from tau.adapters.issue_label import declarations, read_issue_body, read_plan
from tau.adapters.lane_store.bus import BusLaneStore
from tau.adapters.peel_git.cli import CliGitPeel
from tau.adapters.process.subprocess import SubprocessProcess
from tau.adapters.quota_source.local import LocalQuotaSource
from tau.adapters.rollout_journal import JournalRolloutStore
from tau.adapters.rollout_runner import (
    CommandRolloutExecutor,
    DryRunRolloutExecutor,
    GhReleaseSource,
)
from tau.adapters.source_tree.fs import FsSourceTree
from tau.adapters.stack.gh_stack import GhStackTool
from tau.adapters.system_model.repo_extractor import RepoSystemModelExtractor
from tau.adapters.terminal.rex import RexTerminal, RexTerminalHost
from tau.adapters.usage_store.journal import JournalUsageStore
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
from tau.contracts.assurance import AssuranceLedger
from tau.contracts.broker import AutoMergeChecker, CredentialBrokerPort
from tau.contracts.bus import Bus, BusError
from tau.contracts.bus_server import BusServer, ServerSettings
from tau.contracts.classification import BundleClassifierPort, ContentHashCachePort, TaskSpec
from tau.contracts.classification_telemetry import (
    ClassificationTelemetryConfig,
    ClassificationTelemetryPort,
)
from tau.contracts.deck import DeckStore
from tau.contracts.devserver import Devserver
from tau.contracts.forge import Forge, IssueLabel
from tau.contracts.gate_runner import GateRunner
from tau.contracts.git import Git
from tau.contracts.harness import Harness
from tau.contracts.host import HostDriver
from tau.contracts.import_graph import ImportGraph
from tau.contracts.journal import EventStreamFn, GithubWakeEvent
from tau.contracts.lane import WipPolicy
from tau.contracts.peel_git import GitPeelPort
from tau.contracts.pr import PRCreator, Pulls, ReviewContext, Thread
from tau.contracts.process import Process
from tau.contracts.quota_source import QuotaSource
from tau.contracts.rollout import ReleaseSource, RolloutExecutor, RolloutStore
from tau.contracts.ruleset import Rulesets
from tau.contracts.source_tree import SourceTree
from tau.contracts.system_model import SystemModelPort
from tau.contracts.terminal import Terminal
from tau.contracts.usage_store import UsageStore
from tau.domain.bus import validate_retention
from tau.domain.gate import (
    format_gate_run_report as format_gate_run_report,
)
from tau.domain.gate import (
    gate_run_report_payload as gate_run_report_payload,
)
from tau.domain.pr_gate import (
    VALID_AUTHORITY_MODES,
    VALID_PR_BODY_PROFILES,
    parse_principal_map,
    parse_principal_map_config,
)
from tau.domain.prepush_gate import (
    PrePushConfigError as PrePushConfigError,
)
from tau.domain.prepush_gate import (
    format_prepush_gate_report as format_prepush_gate_report,
)
from tau.domain.prepush_gate import (
    prepush_gate_report_payload as prepush_gate_report_payload,
)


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


def harness(kind: str) -> Harness:
    return get_harness(kind)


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
    """Wire `SubprocessGh` with fail-closed broker auth for PR creation."""
    return _broker_forge(repo=repo)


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


def devserver() -> Devserver:
    return HttpDevServerFetcher()


def gate_runner() -> GateRunner:
    return LocalGateRunner(process=process(), env_provider=subprocess_env)


def terminal() -> Terminal:
    return RexTerminal(config.get("rex.block"), process())


def quota_source() -> QuotaSource:
    return LocalQuotaSource(Path.home(), codex_home())


def usage_store() -> UsageStore:
    return JournalUsageStore()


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
    store = BusLaneStore(bus)
    deps = ObserveDeps(
        hosts=terminal_hosts,
        git_workspace=git_ws,
        local_host=local_host,
        classify_screen=classify_any_screen,
        pulls_for_repo=lambda r: pulls(repo=r),
        repo=repo,
        repo_label=repo_label,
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


def pr_review_ports(*, repo: str | None = None) -> ReviewPorts:
    """Wire production review-App token, GitHub review poster, and check-run ports."""
    from tau.adapters.gh_app import review_token
    from tau.adapters.gh_check_run import GhCheckRuns
    from tau.contracts.pr import PullRequest

    resolved_repo = repo or origin_repo_slug()

    def _read_pr(pr_number: int, token: str) -> PullRequest:
        return SubprocessGh(
            repo=resolved_repo,
            token_provider=lambda: token,
            require_token=True,
        ).view_pr_metadata(pr_number)

    return ReviewPorts(
        reviews=GhPrReviews(),
        token=lambda: review_token(resolved_repo),
        checks=GhCheckRuns(),
        pr_reader=_read_pr,
    )


def pr_authority_mode() -> str:
    """Return configured PR authority mode (`three_principal` or `review_quorum`)."""
    from tau.adapters.config import config

    mode = str(config.get("pr.authority_mode")).strip()
    if mode not in VALID_AUTHORITY_MODES:
        raise ValueError(
            f"Unsupported authority_mode {mode!r}; expected one of {sorted(VALID_AUTHORITY_MODES)}"
        )
    return mode


def pr_body_profile() -> str:
    """Return configured PR body profile (`software_pr` or `research_paper`)."""
    from tau.adapters.config import config

    profile = str(config.get("pr.body_profile")).strip()
    if profile not in VALID_PR_BODY_PROFILES:
        raise ValueError(
            f"Unsupported pr.body_profile {profile!r}; "
            f"expected one of {sorted(VALID_PR_BODY_PROFILES)}"
        )
    return profile


def pr_integrator_principal() -> str:
    """Return configured PR integrator principal."""
    from tau.adapters.config import config

    principal = str(config.get("pr.integrator_principal") or "").strip()
    if not principal:
        raise ValueError(
            "pr.integrator_principal must not be empty "
            "(set TAU_PR_INTEGRATOR_PRINCIPAL or pr.integrator_principal)"
        )
    return principal


def pr_principal_map(overrides: Sequence[str] | None = None) -> dict[str, str]:
    """Return configured `pr.principal_map` merged with optional CLI `--principal-map` overrides."""
    from tau.adapters.config import config

    merged = parse_principal_map_config(config.get("pr.principal_map"))
    if overrides:
        override_map = parse_principal_map(overrides)
        override_lower = {k.lower() for k in override_map}
        merged = {k: v for k, v in merged.items() if k.lower() not in override_lower}
        merged.update(override_map)
    return merged


def _broker_forge(*, repo: str | None = None) -> SubprocessGh:
    resolved_repo = repo or origin_repo_slug()
    if not resolved_repo:
        raise ValueError("Cannot resolve GitHub repository from origin. Use a GitHub checkout.")
    from tau.adapters.gh_app import broker_token

    principal = pr_integrator_principal()
    return SubprocessGh(
        repo=resolved_repo,
        token_provider=lambda: broker_token(principal, resolved_repo, capability="push_branch"),
        require_token=True,
    )


def pr_forge(*, repo: str | None = None, authority_mode: str | None = None) -> SubprocessGh:
    """Wire `SubprocessGh` with fail-closed broker auth."""
    mode = pr_authority_mode() if authority_mode is None else authority_mode
    if mode not in VALID_AUTHORITY_MODES:
        raise ValueError(
            f"Unsupported authority_mode {mode!r}; expected one of {sorted(VALID_AUTHORITY_MODES)}"
        )
    return _broker_forge(repo=repo)


def peel_git() -> GitPeelPort:
    """Wire the spike-trunk peel git adapter for the current working directory."""
    return CliGitPeel(process(), Path.cwd())


def _broker_url_and_token() -> tuple[str | None, str | None]:
    from tau.adapters.config import config

    url = str(config.get("broker.url") or "").strip() or None
    bearer = str(config.get("broker.bearer_token") or "").strip() or None
    return url, bearer


def credential_broker() -> CredentialBrokerPort:
    """Wire the control-plane HTTP Git credential broker."""
    from tau.adapters.broker_http import HttpCredentialBroker

    url, bearer = _broker_url_and_token()
    return HttpCredentialBroker(base_url=url, bearer_token=bearer)


def auto_merge_checker() -> AutoMergeChecker | None:
    """Return the control-plane auto-merge checker when the broker URL is configured."""
    from tau.adapters.broker_http import HttpCredentialBroker

    url, bearer = _broker_url_and_token()
    if not url:
        return None
    return HttpCredentialBroker(base_url=url, bearer_token=bearer)


def rulesets() -> Rulesets:
    """Wire the GitHub CLI repository rulesets adapter."""
    from tau.adapters.gh_ruleset import GhRulesets

    return GhRulesets()


def host_driver() -> HostDriver:
    """Wire the Ansible host desired-state driver."""
    return AnsibleHostDriver(process())


def deck_store() -> DeckStore:
    """Wire the filesystem decision deck store."""
    return JournalDeckStore()


def classifier(
    base_url: str = "http://127.0.0.1:8000",
    *,
    model: str = "onejev-local",
) -> BundleClassifierPort:
    """Wire the local OneJev / Flide /v1/systemone classifier adapter."""
    return OneJevClassifierAdapter(base_url=base_url, model=model)


def load_task_bundle(path: Path, *, schema_path: Path | None = None) -> tuple[TaskSpec, ...]:
    """Load and CUE-validate a classification TaskBundle from disk."""
    return _load_task_bundle(path, process=process(), schema_path=schema_path)


def load_task_spec(path: Path, *, schema_path: Path | None = None) -> TaskSpec:
    """Load and CUE-validate a classification TaskSpec from disk."""
    return _load_task_spec(path, process=process(), schema_path=schema_path)


def load_ladder_config(path: Path, *, schema_path: Path | None = None) -> LoadedLadderConfig:
    """Load and CUE-validate a classifier LadderConfig from disk."""
    return _load_ladder_config(path, process=process(), schema_path=schema_path)


def content_hash_cache(root: Path | None = None) -> ContentHashCachePort:
    """Wire the scope-partitioned filesystem content-hash cache."""
    cache_root = root if root is not None else Path.home() / ".cache" / "tau" / "classifier"
    return FsContentHashCache(cache_root)


def load_telemetry_config(
    path: Path = DEFAULT_TELEMETRY_CONFIG,
    *,
    schema_path: Path | None = None,
) -> ClassificationTelemetryConfig:
    """Load and CUE-validate a #ClassificationTelemetryConfig instance from disk."""
    return _load_telemetry_config(path, process=process(), schema_path=schema_path)


def telemetry(state_dir: Path | None = None) -> ClassificationTelemetryPort:
    """Wire the cache_scope-isolated append-only JSONL classification telemetry store."""
    return JournalClassificationTelemetry(state_dir=state_dir)


def default_assurance_ledger_path() -> Path:
    """Resolve default assurance ledger path under the user's local tau state directory."""
    return Path.home() / ".local" / "state" / "tau" / "assurance_ledger.jsonl"


def assurance_ledger(path: Path | None = None) -> AssuranceLedger:
    """Wire the crash-safe append-only JSONL assurance ledger."""
    return JsonlAssuranceLedger(path if path is not None else default_assurance_ledger_path())


def default_deck_path() -> Path:
    """Resolve default deck.jsonl path from TAU_DECK_FILE config or cwd."""
    configured = str(config.get("deck.file")).strip()
    return Path(configured) if configured else Path("deck.jsonl")


def stack(*, repo: str | None = None) -> GhStackTool:
    """Wire the `gh` + `git` stack tool adapter with fail-closed broker auth for writes."""
    from tau.adapters.gh_app import broker_token
    from tau.contracts.stack import StackError

    principal = pr_integrator_principal()

    def _mint_token() -> str | None:
        resolved_repo = repo or origin_repo_slug()
        if not resolved_repo:
            raise StackError(
                "Cannot resolve GitHub repository from origin; "
                "refusing to fall back to ambient gh credentials."
            )
        return broker_token(principal, resolved_repo, capability="push_branch")

    return GhStackTool(
        process(),
        repo=repo,
        token_provider=_mint_token,
        env_provider=subprocess_env,
        require_token=True,
    )


def system_model() -> SystemModelPort:
    """Wire the repository extractor for the federated system model spine."""
    return RepoSystemModelExtractor(process=process())


def rollout_store() -> RolloutStore:
    """Wire the central journal-backed rollout state store (`store.rollout_state`)."""
    return JournalRolloutStore()


def release_source() -> ReleaseSource:
    """Wire the GitHub CLI release and attestation source."""
    return GhReleaseSource()


def rollout_executor(*, dry_run: bool = False) -> RolloutExecutor:
    """Wire the rollout stage executor (dry-run or fail-closed command executor)."""
    if dry_run:
        return DryRunRolloutExecutor()
    return CommandRolloutExecutor(apply_commands={}, probe_commands={}, rollback_commands={})


def exec_tau_git(subcommand: str, argv: list[str]) -> int:
    """Delegate a `git-<subcommand>` wrapper directly to `tau git <subcommand>`."""
    import shutil
    import sys

    tau_bin = shutil.which("tau")
    cmd = (
        [tau_bin, "git", subcommand, *argv]
        if tau_bin
        else [sys.executable, "-m", "tau.entrypoints.cli", "git", subcommand, *argv]
    )
    done = process().run(cmd, cwd=Path.cwd())
    if done.stdout:
        sys.stdout.buffer.write(done.stdout)
    if done.stderr:
        sys.stderr.buffer.write(done.stderr)
    return done.status


def github_event_stream() -> EventStreamFn:
    """Wire the authorized SSE event stream using principal-bound broker credentials."""
    from tau.adapters.config import config
    from tau.adapters.journal_events import stream_github_events

    base_url = str(config.get("broker.url") or "").strip()
    if not base_url:
        raise ValueError(
            "control-plane broker URL is not configured (set TAU_BROKER_URL or broker.url)"
        )
    token = str(config.get("broker.bearer_token") or "").strip()
    if not token:
        raise ValueError(
            "principal-bound broker token is not configured "
            "(set TAU_BROKER_BEARER_TOKEN or broker.bearer_token)"
        )

    def _stream(
        *,
        repo: str,
        events: Sequence[str] | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 30_000,
        max_events: int | None = None,
    ) -> Iterator[GithubWakeEvent]:
        return stream_github_events(
            base_url,
            token=token,
            repo=repo,
            events=events,
            since_seq=since_seq,
            timeout_ms=timeout_ms,
            max_events=max_events,
        )

    return _stream
