"""Pure pre-push gate planner and detached-worktree verifier (#723, #727, #729).

Zero I/O: all inputs are strings, mappings, and value objects.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, cast

from tau.contracts.git import WorktreeState as WorktreeState

_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")


class PrePushConfigError(ValueError):
    """Raised when a pre-push check configuration or path input is missing, malformed, or empty."""


class WorktreeViolationCode(StrEnum):
    """Explicit fail-closed reason codes for worktree verification (#729)."""

    DIRTY_WORKTREE = "dirty_worktree"
    UNTRACKED_FILES = "untracked_files"
    NOT_DETACHED = "not_detached"
    HEAD_SHA_MISMATCH = "head_sha_mismatch"
    INVALID_HEAD_SHA = "invalid_head_sha"
    INVALID_PINNED_SHA = "invalid_pinned_sha"


@dataclass(frozen=True, slots=True)
class CheckRule:
    """One CI-derived pre-push check mapped to repository path globs (#723)."""

    check_id: str
    argv: tuple[str, ...]
    path_globs: tuple[str, ...]
    always_run: bool = False
    kind: str = "check"


@dataclass(frozen=True, slots=True)
class GeneratedConsumerRule:
    """Explicit dependency from generated contract/client globs to consumer checks (#727)."""

    rule_id: str
    artifact_globs: tuple[str, ...]
    consumer_check_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PrePushConfig:
    """Declarative CI-derived pre-push check configuration."""

    checks: tuple[CheckRule, ...]
    generated_consumers: tuple[GeneratedConsumerRule, ...] = ()
    widen_on_unmatched: bool = True


@dataclass(frozen=True, slots=True)
class SelectedCheck:
    """One check selected by `plan_prepush_checks`, with explicit selection reasons."""

    check_id: str
    argv: tuple[str, ...]
    kind: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PrePushPlan:
    """Deterministic pre-push check plan for a set of changed paths."""

    changed_paths: tuple[str, ...]
    selected: tuple[SelectedCheck, ...]
    skipped: tuple[tuple[str, str], ...]
    triggered_consumer_rules: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WorktreeViolation:
    """One fail-closed violation preventing acceptance of a worktree's check results."""

    code: WorktreeViolationCode
    detail: str


@dataclass(frozen=True, slots=True)
class WorktreeVerification:
    """Result of verifying a worktree is clean, detached, and at `pinned_sha`."""

    accepted: bool
    pinned_sha: str
    head_sha: str
    is_detached: bool
    is_dirty: bool
    untracked_files: tuple[str, ...]
    violations: tuple[WorktreeViolation, ...]


FreshnessMode = Literal["hash", "marker"]

DEFAULT_ALLOWED_FRESHNESS_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True, slots=True)
class FreshnessVerdict:
    """Result of verifying a dev-server served module against on-disk content (#728)."""

    ok: bool
    mode: FreshnessMode
    disk_sha256: str
    served_sha256: str
    reason: str


@dataclass(frozen=True, slots=True)
class PrePushGateReport:
    """Combined pre-push plan, detached-worktree, and dev-server freshness report."""

    plan: PrePushPlan | None
    worktree: WorktreeVerification | None
    freshness: FreshnessVerdict | None = None

    @property
    def accepted(self) -> bool:
        """True unless worktree or dev-server freshness verification ran and refused."""
        return (self.worktree is None or self.worktree.accepted) and (
            self.freshness is None or self.freshness.ok
        )


def _normalize_path(raw: str) -> str:
    """Normalize a repo-relative POSIX path, collapsing `.` and rejecting `..` segments."""
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return ""
    segments: list[str] = []
    for seg in cleaned.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise PrePushConfigError(f"path traversal '..' is not allowed: {raw!r}")
        segments.append(seg)
    return "/".join(segments)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    norm = _normalize_path(pattern)
    parts: list[str] = ["^"]
    idx = 0
    length = len(norm)
    while idx < length:
        if norm[idx : idx + 3] == "**/":
            parts.append("(?:.*/)?")
            idx += 3
        elif norm[idx : idx + 2] == "**":
            parts.append(".*")
            idx += 2
        elif norm[idx] == "*":
            parts.append("[^/]*")
            idx += 1
        elif norm[idx] == "?":
            parts.append("[^/]")
            idx += 1
        else:
            parts.append(re.escape(norm[idx]))
            idx += 1
    parts.append("$")
    return re.compile("".join(parts))


def match_glob(path: str, pattern: str) -> bool:
    """Return True if repo-relative POSIX `path` matches `pattern` (supporting `**`)."""
    norm_path = _normalize_path(path)
    norm_pattern = _normalize_path(pattern)
    if not norm_path or not norm_pattern:
        return False
    return bool(_glob_to_regex(norm_pattern).match(norm_path))


def _validate_check_rule(rule: CheckRule, seen_ids: set[str]) -> None:
    check_id = rule.check_id.strip()
    if not check_id:
        raise PrePushConfigError("check rule has an empty check_id")
    if check_id in seen_ids:
        raise PrePushConfigError(f"duplicate check_id: {check_id!r}")
    seen_ids.add(check_id)
    if not rule.argv or any(not tok.strip() for tok in rule.argv):
        raise PrePushConfigError(f"check {check_id!r} must declare a non-empty argv")
    if not rule.always_run and (
        not rule.path_globs or any(not _normalize_path(g) for g in rule.path_globs)
    ):
        raise PrePushConfigError(
            f"check {check_id!r} must declare non-empty path_globs or always_run=True"
        )
    for glob in rule.path_globs:
        _normalize_path(glob)


def _validate_consumer_rule(
    rule: GeneratedConsumerRule,
    seen_rules: set[str],
    known_checks: set[str],
) -> None:
    rule_id = rule.rule_id.strip()
    if not rule_id:
        raise PrePushConfigError("generated consumer rule has an empty rule_id")
    if rule_id in seen_rules:
        raise PrePushConfigError(f"duplicate generated consumer rule_id: {rule_id!r}")
    seen_rules.add(rule_id)
    if not rule.artifact_globs or any(not _normalize_path(g) for g in rule.artifact_globs):
        raise PrePushConfigError(
            f"generated consumer rule {rule_id!r} must declare non-empty artifact_globs"
        )
    if not rule.consumer_check_ids:
        raise PrePushConfigError(
            f"generated consumer rule {rule_id!r} must declare non-empty consumer_check_ids"
        )
    unknown = [cid.strip() for cid in rule.consumer_check_ids if cid.strip() not in known_checks]
    if unknown:
        raise PrePushConfigError(
            f"generated consumer rule {rule_id!r} references unknown check_ids: {unknown}"
        )


def validate_prepush_config(config: PrePushConfig) -> None:
    """Validate `config` fail-closed, raising `PrePushConfigError` on any violation."""
    if not config.checks:
        raise PrePushConfigError("pre-push config must declare at least one check rule")
    seen_checks: set[str] = set()
    for check in config.checks:
        _validate_check_rule(check, seen_checks)
    seen_rules: set[str] = set()
    for consumer in config.generated_consumers:
        _validate_consumer_rule(consumer, seen_rules, seen_checks)


def _expect_str_tuple(raw: object, field: str) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise PrePushConfigError(f"{field} must be a list of strings")
    items = cast("list[object]", raw)
    if not all(isinstance(item, str) for item in items):
        raise PrePushConfigError(f"{field} must contain only strings")
    return tuple(cast("list[str]", items))


def _parse_check_entry(entry: object) -> CheckRule:
    if not isinstance(entry, Mapping):
        raise PrePushConfigError("each check entry must be a mapping")
    data = cast("Mapping[str, object]", entry)
    check_id = data.get("check_id")
    if not isinstance(check_id, str):
        raise PrePushConfigError("check entry missing string check_id")
    cleaned_id = check_id.strip()
    argv = _expect_str_tuple(data.get("argv"), f"checks[{cleaned_id}].argv")
    globs_raw = data.get("path_globs", [])
    path_globs = _expect_str_tuple(globs_raw, f"checks[{cleaned_id}].path_globs")
    always_run = data.get("always_run", False)
    if not isinstance(always_run, bool):
        raise PrePushConfigError(f"checks[{cleaned_id}].always_run must be a boolean")
    kind = data.get("kind", "check")
    if not isinstance(kind, str) or not kind.strip():
        raise PrePushConfigError(f"checks[{cleaned_id}].kind must be a non-empty string")
    return CheckRule(
        check_id=cleaned_id,
        argv=argv,
        path_globs=path_globs,
        always_run=always_run,
        kind=kind.strip(),
    )


def _parse_consumer_entry(entry: object) -> GeneratedConsumerRule:
    if not isinstance(entry, Mapping):
        raise PrePushConfigError("each generated_consumers entry must be a mapping")
    data = cast("Mapping[str, object]", entry)
    rule_id = data.get("rule_id")
    if not isinstance(rule_id, str):
        raise PrePushConfigError("generated_consumers entry missing string rule_id")
    cleaned_rule_id = rule_id.strip()
    artifact_globs = _expect_str_tuple(
        data.get("artifact_globs"), f"generated_consumers[{cleaned_rule_id}].artifact_globs"
    )
    consumer_check_ids = tuple(
        cid.strip()
        for cid in _expect_str_tuple(
            data.get("consumer_check_ids"),
            f"generated_consumers[{cleaned_rule_id}].consumer_check_ids",
        )
    )
    return GeneratedConsumerRule(
        rule_id=cleaned_rule_id,
        artifact_globs=artifact_globs,
        consumer_check_ids=consumer_check_ids,
    )


def parse_prepush_config(data: Mapping[str, object]) -> PrePushConfig:
    """Parse and validate a `PrePushConfig` from a decoded mapping."""
    raw_checks = data.get("checks")
    if not isinstance(raw_checks, list):
        raise PrePushConfigError("pre-push config must contain a 'checks' list")
    checks = tuple(_parse_check_entry(item) for item in cast("list[object]", raw_checks))

    raw_consumers = data.get("generated_consumers", [])
    if not isinstance(raw_consumers, list):
        raise PrePushConfigError("'generated_consumers' must be a list")
    consumers = tuple(_parse_consumer_entry(item) for item in cast("list[object]", raw_consumers))

    widen = data.get("widen_on_unmatched", True)
    if not isinstance(widen, bool):
        raise PrePushConfigError("'widen_on_unmatched' must be a boolean")

    config = PrePushConfig(
        checks=checks,
        generated_consumers=consumers,
        widen_on_unmatched=widen,
    )
    validate_prepush_config(config)
    return config


def parse_prepush_config_toml(toml_text: str) -> PrePushConfig:
    """Parse a declarative TOML pre-push config string."""
    try:
        decoded = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as exc:
        raise PrePushConfigError(f"invalid TOML pre-push config: {exc}") from exc
    return parse_prepush_config(decoded)


def parse_prepush_config_json(json_text: str) -> PrePushConfig:
    """Parse a declarative JSON pre-push config string."""
    try:
        decoded = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise PrePushConfigError(f"invalid JSON pre-push config: {exc}") from exc
    if not isinstance(decoded, dict):
        raise PrePushConfigError("JSON pre-push config must be an object")
    return parse_prepush_config(cast("Mapping[str, object]", decoded))


def _split_command(task_name: str, cmd: str) -> tuple[str, ...]:
    try:
        tokens = tuple(shlex.split(cmd))
    except ValueError as exc:
        raise PrePushConfigError(
            f"invalid shell command in mise task {task_name!r}: {exc}"
        ) from exc
    if not tokens:
        raise PrePushConfigError(f"empty command in mise task {task_name!r}")
    return tokens


def _extract_raw_commands(raw_run: object) -> list[str]:
    if isinstance(raw_run, str) and raw_run.strip():
        return [raw_run.strip()]
    if isinstance(raw_run, list):
        return [
            item.strip()
            for item in cast("list[object]", raw_run)
            if isinstance(item, str) and item.strip()
        ]
    return []


def _task_commands(task_name: str, task_spec: object) -> list[tuple[str, tuple[str, ...]]]:
    raw_run: object = (
        cast("Mapping[str, object]", task_spec).get("run")
        if isinstance(task_spec, Mapping)
        else task_spec
    )
    raw_cmds = _extract_raw_commands(raw_run)
    if len(raw_cmds) == 1:
        return [(task_name, _split_command(task_name, raw_cmds[0]))]
    return [
        (f"{task_name}[{idx}]", _split_command(task_name, cmd)) for idx, cmd in enumerate(raw_cmds)
    ]


def _extract_dep_names(task_spec: object, key: str) -> list[str]:
    if not isinstance(task_spec, Mapping):
        return []
    raw_deps = cast("Mapping[str, object]", task_spec).get(key)
    if isinstance(raw_deps, str) and raw_deps.strip():
        return [raw_deps.strip()]
    if isinstance(raw_deps, list):
        return [
            dep.strip()
            for dep in cast("list[object]", raw_deps)
            if isinstance(dep, str) and dep.strip()
        ]
    return []


def _classify_command_kind(task_name: str, argv: tuple[str, ...]) -> str:
    joined = " ".join(argv).lower()
    name = task_name.lower()
    kind = "check"
    if "format" in joined or "fmt" in name:
        kind = "formatter"
    elif "lint" in name or "credo" in joined or "ruff check" in joined:
        kind = "linter"
    elif "typecheck" in name or "pyright" in joined or "tsc" in joined:
        kind = "typecheck"
    elif "test" in name or "pytest" in joined:
        kind = "test"
    return kind


def _expand_mise_task(
    task_name: str,
    tasks: Mapping[str, object],
    visited: set[str],
    visiting: set[str],
    order: list[str],
) -> None:
    if task_name in visiting:
        raise PrePushConfigError(f"cyclic mise task dependency involving {task_name!r}")
    if task_name in visited:
        return
    if task_name not in tasks:
        raise PrePushConfigError(f"mise.toml references unknown task {task_name!r}")
    task_spec = tasks[task_name]
    if not isinstance(task_spec, (Mapping, str, list)):
        raise PrePushConfigError(f"mise task {task_name!r} has unsupported definition")
    visiting.add(task_name)
    for dep in _extract_dep_names(tasks[task_name], "depends"):
        _expand_mise_task(dep, tasks, visited, visiting, order)
    order.append(task_name)
    for post_dep in _extract_dep_names(tasks[task_name], "depends_post"):
        _expand_mise_task(post_dep, tasks, visited, visiting, order)
    visiting.remove(task_name)
    visited.add(task_name)


def derive_checks_from_mise_toml(
    toml_text: str,
    *,
    root_task: str = "check",
    task_globs: Mapping[str, tuple[str, ...]] | None = None,
    generated_consumers: tuple[GeneratedConsumerRule, ...] = (),
) -> PrePushConfig:
    """Derive CI-enforced pre-push checks directly from a repository's `mise.toml` (#723)."""
    try:
        data = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as exc:
        raise PrePushConfigError(f"invalid mise.toml: {exc}") from exc
    tasks_raw = data.get("tasks")
    if not isinstance(tasks_raw, Mapping) or root_task not in tasks_raw:
        raise PrePushConfigError(f"mise.toml is missing [tasks.{root_task}]")
    tasks = cast("Mapping[str, object]", tasks_raw)

    order: list[str] = []
    _expand_mise_task(root_task, tasks, set(), set(), order)

    glob_overrides = task_globs or {}
    rules: list[CheckRule] = []
    for name in order:
        globs = glob_overrides.get(name, ("**",))
        for check_id, argv in _task_commands(name, tasks[name]):
            rules.append(
                CheckRule(
                    check_id=check_id,
                    argv=argv,
                    path_globs=globs,
                    kind=_classify_command_kind(name, argv),
                )
            )
    config = PrePushConfig(checks=tuple(rules), generated_consumers=generated_consumers)
    validate_prepush_config(config)
    return config


def _apply_consumer_rules(
    path: str,
    rules: tuple[GeneratedConsumerRule, ...],
    reasons_by_id: dict[str, list[str]],
    triggered_consumers: list[str],
) -> bool:
    matched = False
    for rule in rules:
        if any(match_glob(path, glob) for glob in rule.artifact_globs):
            matched = True
            rule_id = rule.rule_id.strip()
            if rule_id not in triggered_consumers:
                triggered_consumers.append(rule_id)
            for cid in rule.consumer_check_ids:
                reasons_by_id[cid.strip()].append(f"generated-consumer:{rule_id}:{path}")
    return matched


def _match_path_into_reasons(
    path: str,
    config: PrePushConfig,
    reasons_by_id: dict[str, list[str]],
    triggered_consumers: list[str],
) -> None:
    matched_any = False
    for check in config.checks:
        if any(match_glob(path, glob) for glob in check.path_globs):
            reasons_by_id[check.check_id.strip()].append(f"path:{path}")
            matched_any = True
    if _apply_consumer_rules(path, config.generated_consumers, reasons_by_id, triggered_consumers):
        matched_any = True
    if not matched_any and config.widen_on_unmatched:
        for check in config.checks:
            reasons_by_id[check.check_id.strip()].append(f"widen:unmatched:{path}")


def _collect_reasons(
    normalized: tuple[str, ...],
    config: PrePushConfig,
) -> tuple[dict[str, list[str]], tuple[str, ...]]:
    reasons_by_id: dict[str, list[str]] = {c.check_id.strip(): [] for c in config.checks}
    triggered_consumers: list[str] = []

    for check in config.checks:
        if check.always_run and normalized:
            reasons_by_id[check.check_id.strip()].append("always_run")

    for path in normalized:
        _match_path_into_reasons(path, config, reasons_by_id, triggered_consumers)

    return reasons_by_id, tuple(triggered_consumers)


def plan_prepush_checks(
    changed_paths: Sequence[str],
    config: PrePushConfig,
) -> PrePushPlan:
    """Deterministically select required pre-push checks for `changed_paths` (#723, #727)."""
    validate_prepush_config(config)
    seen_paths: set[str] = set()
    normalized_list: list[str] = []
    for raw in changed_paths:
        norm = _normalize_path(raw)
        if norm and norm not in seen_paths:
            seen_paths.add(norm)
            normalized_list.append(norm)
    normalized = tuple(normalized_list)

    reasons_by_id, triggered_consumers = _collect_reasons(normalized, config)
    selected: list[SelectedCheck] = []
    skipped: list[tuple[str, str]] = []
    for check in config.checks:
        cid = check.check_id.strip()
        reasons = tuple(dict.fromkeys(reasons_by_id[cid]))
        if reasons:
            selected.append(
                SelectedCheck(
                    check_id=cid,
                    argv=check.argv,
                    kind=check.kind,
                    reasons=reasons,
                )
            )
        else:
            skip_msg = (
                "no changed paths" if not normalized else "no matching paths or consumer rules"
            )
            skipped.append((cid, skip_msg))

    return PrePushPlan(
        changed_paths=normalized,
        selected=tuple(selected),
        skipped=tuple(skipped),
        triggered_consumer_rules=triggered_consumers,
    )


def parse_git_status_porcelain(porcelain_output: str) -> tuple[bool, tuple[str, ...]]:
    """Parse newline- or NUL-delimited `git status --porcelain=v1` output."""
    if "\0" in porcelain_output:
        return parse_git_status_porcelain_z(porcelain_output)
    is_dirty = False
    untracked: list[str] = []
    for line in porcelain_output.splitlines():
        if not line.strip():
            continue
        if line.startswith("?? "):
            untracked.append(line[3:].strip())
        else:
            is_dirty = True
    return is_dirty, tuple(untracked)


def parse_git_status_porcelain_z(porcelain_z_output: str) -> tuple[bool, tuple[str, ...]]:
    """Parse NUL-delimited `git status --porcelain=v1 -z` output unambiguously."""
    records = porcelain_z_output.split("\0")
    is_dirty = False
    untracked: list[str] = []
    idx = 0
    while idx < len(records):
        rec = records[idx]
        idx += 1
        if not rec:
            continue
        if rec.startswith("?? "):
            untracked.append(rec[3:])
            continue
        is_dirty = True
        if any(code in ("R", "C") for code in rec[:2]):
            idx += 1
    return is_dirty, tuple(untracked)


def verify_detached_worktree(
    state: WorktreeState,
    *,
    pinned_sha: str,
) -> WorktreeVerification:
    """Fail-closed guard requiring a clean, detached worktree at `pinned_sha` (#729)."""
    violations: list[WorktreeViolation] = []
    pinned = pinned_sha.strip()
    head = state.head_sha.strip()

    pinned_valid = bool(_HEX_SHA_RE.match(pinned))
    head_valid = bool(_HEX_SHA_RE.match(head))
    if not pinned_valid:
        violations.append(
            WorktreeViolation(
                code=WorktreeViolationCode.INVALID_PINNED_SHA,
                detail=f"pinned_sha must be a 40-character hex commit SHA, got {pinned_sha!r}",
            )
        )
    if not head_valid:
        violations.append(
            WorktreeViolation(
                code=WorktreeViolationCode.INVALID_HEAD_SHA,
                detail=f"head_sha must be a 40-character hex commit SHA, got {state.head_sha!r}",
            )
        )
    if state.is_dirty:
        violations.append(
            WorktreeViolation(
                code=WorktreeViolationCode.DIRTY_WORKTREE,
                detail="worktree has uncommitted staged or unstaged changes",
            )
        )
    if state.untracked_files:
        violations.append(
            WorktreeViolation(
                code=WorktreeViolationCode.UNTRACKED_FILES,
                detail=f"worktree has {len(state.untracked_files)} untracked file(s)",
            )
        )
    if not state.is_detached:
        branch_hint = f" (on branch {state.branch!r})" if state.branch else ""
        violations.append(
            WorktreeViolation(
                code=WorktreeViolationCode.NOT_DETACHED,
                detail=f"worktree must be a detached checkout, not a mutable branch{branch_hint}",
            )
        )
    if pinned_valid and head_valid and head.lower() != pinned.lower():
        violations.append(
            WorktreeViolation(
                code=WorktreeViolationCode.HEAD_SHA_MISMATCH,
                detail=f"worktree HEAD {head.lower()} does not match pinned SHA {pinned.lower()}",
            )
        )

    return WorktreeVerification(
        accepted=len(violations) == 0,
        pinned_sha=pinned.lower() if pinned_valid else pinned,
        head_sha=head.lower() if head_valid else head,
        is_detached=state.is_detached,
        is_dirty=state.is_dirty,
        untracked_files=state.untracked_files,
        violations=tuple(violations),
    )


def prepush_plan_payload(plan: PrePushPlan) -> dict[str, object]:
    """Serialize `PrePushPlan` to a deterministic JSON-compatible mapping."""
    return {
        "changed_paths": list(plan.changed_paths),
        "selected": [
            {
                "check_id": c.check_id,
                "argv": list(c.argv),
                "kind": c.kind,
                "reasons": list(c.reasons),
            }
            for c in plan.selected
        ],
        "skipped": [{"check_id": cid, "reason": reason} for cid, reason in plan.skipped],
        "triggered_consumer_rules": list(plan.triggered_consumer_rules),
    }


def worktree_verification_payload(result: WorktreeVerification) -> dict[str, object]:
    """Serialize `WorktreeVerification` to a deterministic JSON-compatible mapping."""
    return {
        "accepted": result.accepted,
        "pinned_sha": result.pinned_sha,
        "head_sha": result.head_sha,
        "is_detached": result.is_detached,
        "is_dirty": result.is_dirty,
        "untracked_files": list(result.untracked_files),
        "violations": [{"code": v.code.value, "detail": v.detail} for v in result.violations],
    }


_DEVSERVER_URL_RE = re.compile(
    r"^(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*)://(?P<authority>[^/?#]*)(?P<rest>.*)$"
)


_MAX_PORT = 65535


def _validate_port_suffix(port_suffix: str) -> None:
    if not port_suffix:
        return
    if not port_suffix.startswith(":"):
        raise PrePushConfigError(f"freshness URL has malformed host/port suffix: {port_suffix!r}")
    port_str = port_suffix[1:]
    if not port_str.isdigit():
        raise PrePushConfigError(f"freshness URL has invalid port: {port_str!r}")
    port = int(port_str)
    if port < 1 or port > _MAX_PORT:
        raise PrePushConfigError(f"freshness URL port out of range (1..65535): {port}")


def _extract_host(authority: str) -> str:
    if "@" in authority:
        raise PrePushConfigError("freshness URL must not embed credentials")
    if authority.startswith("["):
        end = authority.find("]")
        if end == -1:
            raise PrePushConfigError("freshness URL has malformed IPv6 host")
        _validate_port_suffix(authority[end + 1 :])
        return authority[1:end].lower()
    if ":" in authority:
        host, port_part = authority.split(":", 1)
        _validate_port_suffix(f":{port_part}")
        return host.lower()
    return authority.lower()


def validate_devserver_url(
    url: str,
    *,
    allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_FRESHNESS_HOSTS,
) -> str:
    """Validate a dev-server URL against scheme and allowed-host SSRF guards (#728)."""
    cleaned = url.strip()
    if not cleaned:
        raise PrePushConfigError("freshness URL must not be empty")
    match = _DEVSERVER_URL_RE.match(cleaned)
    if match is None:
        raise PrePushConfigError(f"freshness URL is malformed: {cleaned!r}")
    scheme = match.group("scheme").lower()
    if scheme not in {"http", "https"}:
        raise PrePushConfigError(f"freshness URL scheme must be http or https, got {scheme!r}")
    host = _extract_host(match.group("authority"))
    if not host:
        raise PrePushConfigError("freshness URL must include a host")
    normalized_allowed = frozenset(h.lower() for h in allowed_hosts)
    if host not in normalized_allowed:
        raise PrePushConfigError(
            f"freshness URL host {host!r} is not in allowed local hosts "
            f"{sorted(normalized_allowed)}"
        )
    return cleaned


def _evaluate_hash_freshness(disk_sha256: str, served_sha256: str) -> FreshnessVerdict:
    if disk_sha256 == served_sha256:
        return FreshnessVerdict(
            ok=True,
            mode="hash",
            disk_sha256=disk_sha256,
            served_sha256=served_sha256,
            reason="ok",
        )
    return FreshnessVerdict(
        ok=False,
        mode="hash",
        disk_sha256=disk_sha256,
        served_sha256=served_sha256,
        reason=f"hash mismatch: disk={disk_sha256[:12]} served={served_sha256[:12]}",
    )


def _evaluate_marker_freshness(
    disk_bytes: bytes,
    served_bytes: bytes,
    *,
    disk_sha256: str,
    served_sha256: str,
    marker: str,
) -> FreshnessVerdict:
    marker_bytes = marker.encode("utf-8")
    if marker_bytes not in disk_bytes:
        reason = "marker not found in disk file"
    elif marker_bytes not in served_bytes:
        reason = "marker not found in served module"
    else:
        reason = "ok"
    return FreshnessVerdict(
        ok=reason == "ok",
        mode="marker",
        disk_sha256=disk_sha256,
        served_sha256=served_sha256,
        reason=reason,
    )


def evaluate_devserver_freshness(
    disk_bytes: bytes,
    served_bytes: bytes | None,
    *,
    marker: str | None = None,
    fetch_error: str | None = None,
) -> FreshnessVerdict:
    """Compare dev-server served module bytes against on-disk bytes (#728).

    Fails closed on fetch error, empty served response, hash mismatch, or
    missing canary marker (for transpiled modules).
    """
    mode: FreshnessMode = "marker" if marker is not None else "hash"
    disk_sha256 = hashlib.sha256(disk_bytes).hexdigest()

    early_error: str | None = None
    if marker is not None and marker == "":
        early_error = "empty marker"
    elif fetch_error is not None:
        early_error = f"fetch_error: {fetch_error}"
    elif served_bytes is None or len(served_bytes) == 0:
        early_error = "empty served response"

    if early_error is not None:
        return FreshnessVerdict(
            ok=False,
            mode=mode,
            disk_sha256=disk_sha256,
            served_sha256="",
            reason=early_error,
        )

    assert_served = served_bytes or b""
    served_sha256 = hashlib.sha256(assert_served).hexdigest()
    if marker is None:
        return _evaluate_hash_freshness(disk_sha256, served_sha256)
    return _evaluate_marker_freshness(
        disk_bytes,
        assert_served,
        disk_sha256=disk_sha256,
        served_sha256=served_sha256,
        marker=marker,
    )


def freshness_verdict_payload(verdict: FreshnessVerdict) -> dict[str, object]:
    """Serialize `FreshnessVerdict` to a deterministic JSON-compatible mapping."""
    return {
        "ok": verdict.ok,
        "mode": verdict.mode,
        "disk_sha256": verdict.disk_sha256,
        "served_sha256": verdict.served_sha256,
        "reason": verdict.reason,
    }


def prepush_gate_report_payload(report: PrePushGateReport) -> dict[str, object]:
    """Serialize `PrePushGateReport` to a deterministic JSON-compatible mapping."""
    return {
        "accepted": report.accepted,
        "plan": prepush_plan_payload(report.plan) if report.plan is not None else None,
        "worktree": (
            worktree_verification_payload(report.worktree) if report.worktree is not None else None
        ),
        "freshness": (
            freshness_verdict_payload(report.freshness) if report.freshness is not None else None
        ),
    }


def format_prepush_gate_report(report: PrePushGateReport) -> str:
    """Render `PrePushGateReport` as deterministic human-readable text."""
    lines: list[str] = []
    if report.worktree is not None:
        status = "PASS" if report.worktree.accepted else "REFUSE"
        lines.append(
            f"worktree {status}: head={report.worktree.head_sha} "
            f"pinned={report.worktree.pinned_sha} detached={report.worktree.is_detached}"
        )
        for violation in report.worktree.violations:
            lines.append(f"  violation [{violation.code.value}]: {violation.detail}")
    if report.freshness is not None:
        status = "PASS" if report.freshness.ok else "REFUSE"
        served_short = report.freshness.served_sha256[:12] or "none"
        lines.append(
            f"freshness {status} ({report.freshness.mode}): "
            f"disk={report.freshness.disk_sha256[:12]} "
            f"served={served_short} "
            f"[{report.freshness.reason}]"
        )
    if report.plan is not None:
        for check in report.plan.selected:
            reasons = ", ".join(check.reasons)
            lines.append(
                f"run  {check.check_id:<18} ({check.kind}): {' '.join(check.argv)} [{reasons}]"
            )
        for check_id, reason in report.plan.skipped:
            lines.append(f"skip {check_id:<18} ({reason})")
    return "\n".join(lines)
