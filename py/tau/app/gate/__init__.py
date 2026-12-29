"""Resource-oriented gate actions (`gate.plan`, `gate.check`)."""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from pathlib import Path

from tau.contracts.devserver import Devserver, DevServerFetchError
from tau.contracts.gate_runner import GateRunner
from tau.contracts.git import Git
from tau.domain.gate import (
    CheckOutcome,
    GateHook,
    GatePlan,
    GateRunReport,
    GateTier,
    ScopedCheck,
    compute_check_key,
    diff_blobs,
    find_stale_inputs,
    plan_gate,
    plan_scoped_gate,
)
from tau.domain.prepush_gate import (
    FreshnessVerdict,
    PrePushConfig,
    PrePushConfigError,
    PrePushGateReport,
    PrePushPlan,
    WorktreeVerification,
    derive_checks_from_mise_toml,
    evaluate_devserver_freshness,
    parse_prepush_config_json,
    parse_prepush_config_toml,
    plan_prepush_checks,
    validate_devserver_url,
    verify_detached_worktree,
)

__all__ = ["check", "plan", "run"]


def plan(changed_files: Sequence[str], *, tier: GateTier = "T1") -> GatePlan:
    """Compute the deterministic assurance gate plan for `changed_files`."""
    return plan_gate(changed_files, tier=tier)


def _read_text_or_raise(path: Path, label: str) -> str:
    if not path.is_file():
        raise PrePushConfigError(f"{label} not found: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PrePushConfigError(f"cannot read {label} {path}: {exc}") from exc


def _read_bytes_or_raise(path: Path, label: str) -> bytes:
    if not path.is_file():
        raise PrePushConfigError(f"{label} not found: {path}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise PrePushConfigError(f"cannot read {label} {path}: {exc}") from exc


def _load_config(
    config_path: Path | None,
    mise_toml_path: Path | None,
    worktree: Path | None,
    has_files: bool,
) -> PrePushConfig | None:
    if config_path is not None:
        raw = _read_text_or_raise(config_path, "pre-push config")
        parser = (
            parse_prepush_config_json
            if config_path.suffix.lower() == ".json"
            else parse_prepush_config_toml
        )
        return parser(raw)
    mise_source = mise_toml_path or (
        ((worktree or Path.cwd()) / "mise.toml") if has_files else None
    )
    if mise_source is not None:
        return derive_checks_from_mise_toml(_read_text_or_raise(mise_source, "mise.toml"))
    return None


def _check_freshness(
    freshness_url: str,
    freshness_file: Path,
    *,
    freshness_marker: str | None,
    freshness_timeout: float,
    devserver: Devserver,
) -> FreshnessVerdict:
    validated_url = validate_devserver_url(freshness_url)
    disk_bytes = _read_bytes_or_raise(freshness_file, "freshness file")
    try:
        served_bytes = devserver.fetch_bytes(validated_url, timeout_s=freshness_timeout)
    except DevServerFetchError as exc:
        return evaluate_devserver_freshness(
            disk_bytes,
            None,
            marker=freshness_marker,
            fetch_error=str(exc),
        )
    return evaluate_devserver_freshness(
        disk_bytes,
        served_bytes,
        marker=freshness_marker,
    )


def _validate_check_args(  # noqa: PLR0913
    *,
    has_files: bool,
    config_path: Path | None,
    mise_toml_path: Path | None,
    worktree: Path | None,
    pinned_sha: str | None,
    freshness_url: str | None,
    freshness_file: Path | None,
    freshness_marker: str | None,
    freshness_timeout: float,
) -> None:
    if config_path is not None and mise_toml_path is not None:
        raise PrePushConfigError("specify at most one of --config or --mise-toml")
    if worktree is not None and pinned_sha is None:
        raise PrePushConfigError("--worktree requires --pinned-sha")
    if (freshness_url is None) != (freshness_file is None):
        raise PrePushConfigError("--freshness-url and --freshness-file must be provided together")
    if freshness_marker is not None and freshness_url is None:
        raise PrePushConfigError("--freshness-marker requires --freshness-url and --freshness-file")
    if not math.isfinite(freshness_timeout) or freshness_timeout <= 0:
        raise PrePushConfigError(
            f"--freshness-timeout must be finite and positive, got {freshness_timeout}"
        )
    if not any((config_path, mise_toml_path, pinned_sha, freshness_url, has_files)):
        raise PrePushConfigError(
            "provide changed files with a check config, --pinned-sha to verify a worktree, "
            "or --freshness-url with --freshness-file to verify dev-server freshness"
        )


def check(  # noqa: PLR0913 - CLI flags and injected ports for gate check
    changed_files: Sequence[str] = (),
    *,
    config_path: Path | None = None,
    mise_toml_path: Path | None = None,
    worktree: Path | None = None,
    pinned_sha: str | None = None,
    freshness_url: str | None = None,
    freshness_file: Path | None = None,
    freshness_marker: str | None = None,
    freshness_timeout: float = 5.0,
    git: Git,
    devserver: Devserver | None = None,
) -> PrePushGateReport:
    """Plan CI-derived pre-push checks, verify worktree, and check dev-server freshness."""
    _validate_check_args(
        has_files=bool(changed_files),
        config_path=config_path,
        mise_toml_path=mise_toml_path,
        worktree=worktree,
        pinned_sha=pinned_sha,
        freshness_url=freshness_url,
        freshness_file=freshness_file,
        freshness_marker=freshness_marker,
        freshness_timeout=freshness_timeout,
    )
    cfg = _load_config(config_path, mise_toml_path, worktree, bool(changed_files))
    computed_plan: PrePushPlan | None = (
        plan_prepush_checks(changed_files, cfg) if cfg is not None else None
    )
    verification: WorktreeVerification | None = None
    if pinned_sha is not None:
        verification = verify_detached_worktree(
            git.worktree_state(worktree or Path.cwd()), pinned_sha=pinned_sha
        )
    freshness: FreshnessVerdict | None = None
    if freshness_url is not None and freshness_file is not None:
        if devserver is None:
            raise PrePushConfigError("devserver fetcher port is required for freshness check")
        freshness = _check_freshness(
            freshness_url,
            freshness_file,
            freshness_marker=freshness_marker,
            freshness_timeout=freshness_timeout,
            devserver=devserver,
        )
    return PrePushGateReport(plan=computed_plan, worktree=verification, freshness=freshness)


def _execute_pending(
    pending: Sequence[tuple[ScopedCheck, str]],
    gate_runner: GateRunner,
) -> tuple[list[CheckOutcome], bool]:
    outcomes: list[CheckOutcome] = []
    passed = True
    for check, key in pending:
        check_start = time.monotonic()
        status = gate_runner.run_check(check.argv, cwd_rel=check.cwd_rel)
        elapsed = time.monotonic() - check_start
        if status == 0:
            gate_runner.cache_mark_passed(key)
            outcomes.append(
                CheckOutcome(
                    name=check.name,
                    target=check.target,
                    key=key,
                    status="passed",
                    elapsed_s=elapsed,
                )
            )
        else:
            passed = False
            outcomes.append(
                CheckOutcome(
                    name=check.name,
                    target=check.target,
                    key=key,
                    status="failed",
                    elapsed_s=elapsed,
                )
            )
    return outcomes, passed


def run(
    changed_files: Sequence[str] | None = None,
    *,
    hook: GateHook = "pre-commit",
    gate_runner: GateRunner,
) -> GateRunReport:
    """Run affected-scope checks with content-addressed caching for `hook` (#791)."""
    started = time.monotonic()
    worktree = gate_runner.worktree_blobs()
    staged = gate_runner.staged_blobs()
    head = gate_runner.head_blobs()
    target_blobs = head if hook == "pre-push" else staged
    changed = (
        tuple(changed_files)
        if changed_files is not None
        else diff_blobs(head, staged if hook == "pre-commit" else worktree)
    )
    computed = plan_scoped_gate(target_blobs, changed, hook=hook)

    cached_outcomes: list[CheckOutcome] = []
    pending: list[tuple[ScopedCheck, str]] = []
    for scoped_check in computed.checks:
        key = compute_check_key(scoped_check, target_blobs)
        if gate_runner.cache_has_passed(key):
            cached_outcomes.append(
                CheckOutcome(
                    name=scoped_check.name,
                    target=scoped_check.target,
                    key=key,
                    status="cached",
                )
            )
        else:
            pending.append((scoped_check, key))

    if pending:
        stale = find_stale_inputs([c for c, _ in pending], target_blobs, worktree)
        if stale:
            return GateRunReport(
                hook=hook,
                passed=False,
                changed_files=computed.changed_files,
                outcomes=tuple(cached_outcomes),
                skipped=computed.skipped,
                stale_inputs=stale,
                elapsed_s=time.monotonic() - started,
            )

    ran_outcomes, passed = _execute_pending(pending, gate_runner)
    return GateRunReport(
        hook=hook,
        passed=passed,
        changed_files=computed.changed_files,
        outcomes=tuple(cached_outcomes + ran_outcomes),
        skipped=computed.skipped,
        elapsed_s=time.monotonic() - started,
    )
