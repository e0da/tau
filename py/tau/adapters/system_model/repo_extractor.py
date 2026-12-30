"""Repository extractor driver for the `system_model` port (#648, #649)."""

from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path
from typing import Any, cast

from tau.adapters.config import gh_repo, subprocess_env
from tau.adapters.gh_pr import parse_github_repo_slug
from tau.contracts.process import Process
from tau.contracts.system_model import (
    AssumptionSpec,
    BackingServiceSpec,
    BehaviorSpec,
    CiWorkerNodeSpec,
    CiWorkerPausePolicySpec,
    CiWorkerPoolSpec,
    ClaimSpec,
    DraftToReadyPolicySpec,
    ExtractedFact,
    PrincipalSpec,
    ProcessSpec,
    QuorumRequirementSpec,
    ReadyToMergePolicySpec,
    RepoAuthorityBindingSpec,
    ReviewGroupSpec,
    ReviewPolicySpec,
    RolloutPolicySpec,
    RolloutTargetSpec,
    StoreSpec,
    SurfaceSpec,
    SystemModel,
    SystemModelNotFoundError,
    SystemModelPort,
    TransitionalStoreAdapterSpec,
    TrustBoundarySpec,
)
from tau.domain.cue_errors import format_cue_error
from tau.domain.pr_gate import optional_system_model_checkout_error

_WRITE_MODE_CHARS = frozenset({"w", "a", "x", "+"})
_EX_DEFMODULE_RE = re.compile(r"^\s*defmodule\s+([A-Z][A-Za-z0-9_.]+)\s+do", re.MULTILINE)
_EX_OTP_USE_RE = re.compile(r"^\s*use\s+(GenServer|Supervisor|DynamicSupervisor)\b", re.MULTILINE)
_EX_SUPERVISED_CHILD_RE = re.compile(
    r"""(?:id:\s*|start:\s*\{|\{\s*)(Tau\.[A-Za-z0-9_.]+|Bandit)\b"""
)


_SYSTEM_MODEL_REL = "schemas/system_model.cue"
_TRACKED_MODEL_REFS: tuple[str, ...] = ("HEAD", "origin/HEAD", "origin/main")
_GIT_OVERRIDE_ENV_KEYS = frozenset({"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"})


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in subprocess_env().items() if k not in _GIT_OVERRIDE_ENV_KEYS}


def _find_repo_root(start: Path | None = None) -> Path | None:
    cur = (start or Path.cwd()).resolve()
    search_start = cur.parent if cur.is_file() else cur
    for candidate in (search_start, *search_start.parents):
        model_path = candidate / "schemas" / "system_model.cue"
        if model_path.is_file():
            return candidate
        if model_path.is_symlink() or model_path.exists():
            raise RuntimeError(
                f"invalid {_SYSTEM_MODEL_REL} at {model_path}: "
                "expected a regular file, found a broken symlink or non-file entry"
            )
        if (candidate / ".git").exists() or (candidate / ".git").is_symlink():
            return None
    return None


def _verified_worktree_root(cwd: Path) -> Path | None:
    env = _clean_git_env()
    inside = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return None
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if top.returncode != 0 or not top.stdout.strip():
        return None
    toplevel = Path(top.stdout.strip()).resolve()
    if not cwd.is_relative_to(toplevel):
        return None
    git_marker = toplevel / ".git"
    return toplevel if (git_marker.exists() or git_marker.is_symlink()) else None


def _tracked_system_model_ref(toplevel: Path) -> str | None:
    env = _clean_git_env()
    in_index = subprocess.run(
        ["git", "-C", str(toplevel), "ls-files", "--error-unmatch", _SYSTEM_MODEL_REL],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if in_index.returncode == 0:
        return "git index"
    for ref in _TRACKED_MODEL_REFS:
        res = subprocess.run(
            ["git", "-C", str(toplevel), "cat-file", "-e", f"{ref}:{_SYSTEM_MODEL_REL}"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            return ref
    return None


def verified_worktree_origin_and_model_tracking(
    start: Path | None = None,
) -> tuple[str | None, str | None]:
    """Return `(origin_slug, tracked_model_ref)` only when `start` is inside a git worktree."""
    cwd = (start or Path.cwd()).resolve()
    toplevel = _verified_worktree_root(cwd)
    if toplevel is None:
        return None, None
    remote = subprocess.run(
        ["git", "-C", str(toplevel), "remote", "get-url", "origin"],
        env=_clean_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    local_slug = parse_github_repo_slug(remote.stdout) if remote.returncode == 0 else None
    if local_slug is None:
        return None, None
    return local_slug, _tracked_system_model_ref(toplevel)


def resolve_effective_target_repo(repo: str | None) -> str | None:
    """Return explicit repo override or ambient `GH_REPO`, if configured."""
    cleaned = (repo or "").strip()
    if cleaned:
        return cleaned
    return gh_repo()


def load_optional_system_model(
    system_model: SystemModelPort | None,
    *,
    authority_mode: str = "three_principal",
    target_repo: str | None = None,
) -> SystemModel | None:
    """Load system model; allow `None` only for verified non-model checkouts outside quorum mode."""
    if system_model is None:
        return None
    if authority_mode == "review_quorum":
        return system_model.load_model()
    try:
        return system_model.load_model()
    except SystemModelNotFoundError as exc:
        local_slug, tracked_ref = verified_worktree_origin_and_model_tracking()
        err = optional_system_model_checkout_error(
            local_repo_slug=local_slug,
            target_repo=resolve_effective_target_repo(target_repo),
            tracked_model_ref=tracked_ref,
            detail=str(exc),
        )
        if err is not None:
            raise RuntimeError(err) from exc
        return None


class RepoSystemModelExtractor:
    """Loads `schemas/system_model.cue` via `cue export` and extracts static repo facts."""

    def __init__(self, process: Process) -> None:
        self._process = process

    def load_model(self, repo_root: Path | None = None) -> SystemModel:
        start = (repo_root or Path.cwd()).resolve()
        root = _find_repo_root(start)
        if root is None:
            raise SystemModelNotFoundError(start)
        result = self._process.run(
            ["cue", "export", "-e", "system_model", "./schemas"],
            cwd=root,
        )
        if result.status != 0:
            raise RuntimeError(format_cue_error(result.err or result.out))
        raw = cast(dict[str, Any], json.loads(result.out))
        return _parse_system_model(raw)

    def extract_facts(
        self,
        model: SystemModel,
        repo_root: Path | None = None,
    ) -> tuple[ExtractedFact, ...]:
        start = (repo_root or Path.cwd()).resolve()
        root = _find_repo_root(start)
        if root is None:
            if repo_root is None:
                raise SystemModelNotFoundError(start)
            root = start
        facts: list[ExtractedFact] = []
        facts.extend(_extract_local_store_writes(model, root))
        facts.extend(_extract_elixir_supervision_facts(root))
        facts.extend(_extract_behavior_paths(model, root))
        return tuple(facts)


def _parse_system_model(raw: dict[str, Any]) -> SystemModel:
    processes = {
        pid: ProcessSpec(
            id=pid,
            workspace=spec["workspace"],
            kind=spec["kind"],
            bound_to=tuple(spec.get("bound_to", ())),
            supervised_children=tuple(spec.get("supervised_children", ())),
        )
        for pid, spec in raw.get("processes", {}).items()
    }
    backing_services = {
        bid: BackingServiceSpec(
            id=bid,
            kind=spec["kind"],
            description=spec["description"],
        )
        for bid, spec in raw.get("backing_services", {}).items()
    }
    stores = {
        sid: StoreSpec(
            id=sid,
            role=spec["role"],
            scope=spec["scope"],
            hosted_by=spec["hosted_by"],
            owner_process=spec["owner_process"],
            bound_to=tuple(spec.get("bound_to", ())),
            intent_owner=spec["intent_owner"],
        )
        for sid, spec in raw.get("stores", {}).items()
    }
    transitional_store_adapters = {
        tid: TransitionalStoreAdapterSpec(
            id=tid,
            path=spec["path"],
            reason_kind=spec["reason_kind"],
            tracking_issue=spec["tracking_issue"],
            sunset_trigger=spec["sunset_trigger"],
            store=spec.get("store"),
        )
        for tid, spec in raw.get("transitional_store_adapters", {}).items()
    }
    surfaces = {
        sfid: SurfaceSpec(
            id=sfid,
            kind=spec["kind"],
            bound_to=tuple(spec.get("bound_to", ())),
        )
        for sfid, spec in raw.get("surfaces", {}).items()
    }
    assumptions = {
        aid: AssumptionSpec(
            id=aid,
            statement=spec["statement"],
            status=spec["status"],
            owner=spec["owner"],
            monitored_by=spec.get("monitored_by"),
        )
        for aid, spec in raw.get("assumptions", {}).items()
    }
    behaviors = {
        bid: BehaviorSpec(
            id=bid,
            summary=spec["summary"],
            implemented_by=tuple(spec.get("implemented_by", ())),
            surfaces=tuple(spec.get("surfaces", ())),
            inputs=tuple(spec.get("inputs", ())),
            outputs=tuple(spec.get("outputs", ())),
            multi_impl_rationale=spec.get("multi_impl_rationale"),
            conformance_suite=spec.get("conformance_suite"),
            claims=tuple(spec.get("claims", ())),
        )
        for bid, spec in raw.get("behaviors", {}).items()
    }
    claims = {
        cid: ClaimSpec(
            id=cid,
            goal=spec["goal"],
            property_class=spec["property_class"],
            subjects=tuple(spec.get("subjects", ())),
            required_evidence=spec["required_evidence"],
            observed_evidence=spec["observed_evidence"],
            conformance_bridge=spec["conformance_bridge"],
            assumptions=tuple(spec.get("assumptions", ())),
            open_defeaters=tuple(spec.get("open_defeaters", ())),
        )
        for cid, spec in raw.get("claims", {}).items()
    }
    trust_boundaries = {
        tbid: TrustBoundarySpec(
            id=tbid,
            description=spec["description"],
            allowed_harnesses=tuple(spec.get("allowed_harnesses", ())),
            authority_profile=spec["authority_profile"],
        )
        for tbid, spec in raw.get("trust_boundaries", {}).items()
    }
    principals = {
        pid: PrincipalSpec(
            id=pid,
            kind=spec["kind"],
            trust_boundary=spec["trust_boundary"],
            capabilities=tuple(spec.get("capabilities", ())),
            description=spec["description"],
        )
        for pid, spec in raw.get("principals", {}).items()
    }
    repo_authority_bindings = {
        rbid: RepoAuthorityBindingSpec(
            id=rbid,
            trust_boundary=spec["trust_boundary"],
            authority_profile=spec["authority_profile"],
            approver_principal=spec.get("approver_principal"),
            author_principal=spec.get("author_principal"),
            review_principal=spec.get("review_principal"),
        )
        for rbid, spec in raw.get("repo_authority_bindings", {}).items()
    }
    review_groups = {
        rgid: ReviewGroupSpec(
            id=rgid,
            description=spec["description"],
            trust_boundary=spec["trust_boundary"],
            member_kind=spec["member_kind"],
            members=tuple(spec.get("members", ())),
        )
        for rgid, spec in raw.get("review_groups", {}).items()
    }
    review_policies = {
        rpid: _parse_review_policy(rpid, spec)
        for rpid, spec in raw.get("review_policies", {}).items()
    }
    rollout_policies = {
        rpid: _parse_rollout_policy(rpid, spec)
        for rpid, spec in raw.get("rollout_policies", {}).items()
    }
    ci_worker_pools = {
        cpid: _parse_ci_worker_pool(cpid, spec)
        for cpid, spec in raw.get("ci_worker_pools", {}).items()
    }
    return SystemModel(
        processes=processes,
        backing_services=backing_services,
        stores=stores,
        transitional_store_adapters=transitional_store_adapters,
        surfaces=surfaces,
        assumptions=assumptions,
        behaviors=behaviors,
        claims=claims,
        trust_boundaries=trust_boundaries,
        principals=principals,
        repo_authority_bindings=repo_authority_bindings,
        review_groups=review_groups,
        review_policies=review_policies,
        rollout_policies=rollout_policies,
        ci_worker_pools=ci_worker_pools,
    )


def _parse_quorum_requirement(spec: dict[str, Any]) -> QuorumRequirementSpec:
    return QuorumRequirementSpec(
        group=spec["group"],
        min_approvals=int(spec["min_approvals"]),
        exclude_author=bool(spec.get("exclude_author", True)),
        allow_overlap=bool(spec.get("allow_overlap", False)),
        path_globs=tuple(spec.get("path_globs", ())),
    )


def _parse_review_policy(rpid: str, spec: dict[str, Any]) -> ReviewPolicySpec:
    d2r = spec["draft_to_ready"]
    r2m = spec["ready_to_merge"]
    return ReviewPolicySpec(
        id=rpid,
        description=spec["description"],
        trust_boundary=spec["trust_boundary"],
        draft_to_ready=DraftToReadyPolicySpec(
            quorums=tuple(_parse_quorum_requirement(q) for q in d2r.get("quorums", ())),
            require_ci_green=bool(d2r.get("require_ci_green", True)),
            require_zero_unresolved_threads=bool(d2r.get("require_zero_unresolved_threads", True)),
            require_zero_changes_requested=bool(d2r.get("require_zero_changes_requested", True)),
            require_zero_unresolved_decisions=bool(
                d2r.get("require_zero_unresolved_decisions", True)
            ),
        ),
        ready_to_merge=ReadyToMergePolicySpec(
            require_draft_to_ready=bool(r2m.get("require_draft_to_ready", True)),
            quorums=tuple(_parse_quorum_requirement(q) for q in r2m.get("quorums", ())),
            stacked_merge_method=r2m["stacked_merge_method"],
            standalone_merge_method=r2m["standalone_merge_method"],
        ),
    )


def _parse_rollout_target(tid: str, spec: dict[str, Any]) -> RolloutTargetSpec:
    return RolloutTargetSpec(
        id=tid,
        description=spec["description"],
        kind=spec["kind"],
        stage=int(spec["stage"]),
        channel=spec["channel"],
        artifact_kind=spec["artifact_kind"],
        trust_boundary=spec["trust_boundary"],
        health_probe=spec["health_probe"],
        require_attestation=bool(spec.get("require_attestation", True)),
    )


def _parse_rollout_policy(rpid: str, spec: dict[str, Any]) -> RolloutPolicySpec:
    targets = {
        tid: _parse_rollout_target(tid, tspec) for tid, tspec in spec.get("targets", {}).items()
    }
    return RolloutPolicySpec(
        id=rpid,
        description=spec["description"],
        trust_boundary=spec["trust_boundary"],
        targets=targets,
        require_monotonic_semver=bool(spec.get("require_monotonic_semver", True)),
        auto_rollback_on_failure=bool(spec.get("auto_rollback_on_failure", True)),
        quarantine_failed_release=bool(spec.get("quarantine_failed_release", True)),
        require_prior_stage_healthy=bool(spec.get("require_prior_stage_healthy", True)),
    )


def _parse_ci_worker_node(worker_id: str, spec: dict[str, Any]) -> CiWorkerNodeSpec:
    raw_pp = spec.get("pause_policy")
    pause_policy = (
        CiWorkerPausePolicySpec(
            allowed_reasons=tuple(raw_pp["allowed_reasons"]),
            drain_active_lease=bool(raw_pp["drain_active_lease"]),
            manual_allowed=bool(raw_pp.get("manual_allowed", True)),
            auto_pause_triggers=tuple(raw_pp.get("auto_pause_triggers", ())),
        )
        if raw_pp is not None
        else None
    )
    return CiWorkerNodeSpec(
        id=worker_id,
        description=spec["description"],
        priority=int(spec["priority"]),
        trust_boundary=spec["trust_boundary"],
        availability=spec["availability"],
        capabilities=tuple(spec["capabilities"]),
        pause_policy=pause_policy,
        pause_reason=spec.get("pause_reason"),
    )


def _parse_ci_worker_pool(pool_id: str, spec: dict[str, Any]) -> CiWorkerPoolSpec:
    raw_workers = spec["workers"]
    workers = {wid: _parse_ci_worker_node(wid, wspec) for wid, wspec in raw_workers.items()}
    return CiWorkerPoolSpec(
        id=pool_id,
        description=spec["description"],
        trust_boundary=spec["trust_boundary"],
        ci_principal=spec["ci_principal"],
        repo_visibility=spec["repo_visibility"],
        failover_grace_seconds=int(spec["failover_grace_seconds"]),
        heartbeat_stale_seconds=int(spec["heartbeat_stale_seconds"]),
        max_infra_retries=int(spec["max_infra_retries"]),
        workers=workers,
        reject_fork_prs=bool(spec["reject_fork_prs"]),
        pending_rerequest_blocks=bool(spec.get("pending_rerequest_blocks", True)),
    )


def _open_mode_is_write(call: ast.Call, *, mode_arg_index: int) -> bool:
    mode_node: ast.expr | None = None
    if len(call.args) > mode_arg_index:
        mode_node = call.args[mode_arg_index]
    else:
        for kw in call.keywords:
            if kw.arg == "mode":
                mode_node = kw.value
                break
    return (
        isinstance(mode_node, ast.Constant)
        and isinstance(mode_node.value, str)
        and any(ch in _WRITE_MODE_CHARS for ch in mode_node.value)
    )


def _attr_write_detail(func: ast.Attribute, node: ast.Call) -> str | None:
    attr = func.attr
    detail: str | None = None
    if attr in {"write_text", "write_bytes"}:
        detail = f"{attr}("
    elif attr == "open" and _open_mode_is_write(node, mode_arg_index=0):
        detail = "Path.open(write)"
    elif attr == "replace":
        if len(node.args) == 1 and not node.keywords:
            detail = "Path.replace("
        elif isinstance(func.value, ast.Name) and func.value.id == "os":
            detail = "os.replace("
    return detail


def _call_write_detail(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name) and func.id == "open":
        return "open(..., write)" if _open_mode_is_write(node, mode_arg_index=1) else None
    if isinstance(func, ast.Attribute):
        return _attr_write_detail(func, node)
    return None


def _find_local_store_write(source: str) -> str | None:
    """AST-based detector for real local-disk file writes."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            detail = _call_write_detail(node)
            if detail is not None:
                return detail
    return None


def _extract_local_store_writes(model: SystemModel, root: Path) -> list[ExtractedFact]:
    facts: list[ExtractedFact] = []
    for store_id in sorted(model.stores):
        store = model.stores[store_id]
        for rel_path in store.bound_to:
            if not rel_path.startswith("py/tau/"):
                continue
            full = root / rel_path
            if not full.is_file():
                continue
            text = full.read_text(encoding="utf-8")
            detail = _find_local_store_write(text)
            if detail is not None:
                facts.append(
                    ExtractedFact(
                        kind="local_store_write",
                        subject_id=store_id,
                        source_path=rel_path,
                        detail=detail,
                    )
                )
    return facts


def _extract_otp_modules(root: Path) -> list[ExtractedFact]:
    ex_lib = root / "ex" / "lib" / "tau"
    if not ex_lib.is_dir():
        return []
    facts: list[ExtractedFact] = []
    for ex_file in sorted(ex_lib.rglob("*.ex")):
        text = ex_file.read_text(encoding="utf-8")
        if not _EX_OTP_USE_RE.search(text):
            continue
        mod_match = _EX_DEFMODULE_RE.search(text)
        if mod_match:
            facts.append(
                ExtractedFact(
                    kind="otp_module_defined",
                    subject_id="process.tau_server",
                    source_path=ex_file.relative_to(root).as_posix(),
                    detail=mod_match.group(1),
                )
            )
    return facts


def _extract_supervised_children(root: Path) -> list[ExtractedFact]:
    runtime_files = (
        root / "ex" / "lib" / "tau" / "entrypoints" / "application.ex",
        root / "ex" / "lib" / "tau" / "entrypoints" / "journal" / "runtime.ex",
    )
    facts: list[ExtractedFact] = []
    seen_children: set[str] = set()
    for rt_file in runtime_files:
        if not rt_file.is_file():
            continue
        text = rt_file.read_text(encoding="utf-8")
        rel = rt_file.relative_to(root).as_posix()
        for match in _EX_SUPERVISED_CHILD_RE.finditer(text):
            child = match.group(1)
            if child not in seen_children:
                seen_children.add(child)
                facts.append(
                    ExtractedFact(
                        kind="otp_child_supervised",
                        subject_id="process.tau_server",
                        source_path=rel,
                        detail=child,
                    )
                )
    return facts


def _extract_elixir_supervision_facts(root: Path) -> list[ExtractedFact]:
    return [*_extract_otp_modules(root), *_extract_supervised_children(root)]


def _confined_repo_path_exists(root: Path, rel_path: str) -> bool:
    if not rel_path.strip() or Path(rel_path).is_absolute():
        return False
    resolved_root = root.resolve()
    candidate = (resolved_root / rel_path).resolve()
    return (
        candidate.is_relative_to(resolved_root)
        and candidate != resolved_root
        and candidate.exists()
    )


def _extract_behavior_paths(model: SystemModel, root: Path) -> list[ExtractedFact]:
    facts: list[ExtractedFact] = []
    for behavior_id in sorted(model.behaviors):
        behavior = model.behaviors[behavior_id]
        paths: list[str] = [*behavior.implemented_by]
        if behavior.conformance_suite and behavior.conformance_suite.strip():
            paths.append(behavior.conformance_suite)
        for rel_path in paths:
            if _confined_repo_path_exists(root, rel_path):
                facts.append(
                    ExtractedFact(
                        kind="bound_path_exists",
                        subject_id=behavior_id,
                        source_path=rel_path,
                        detail="exists",
                    )
                )
    return facts
