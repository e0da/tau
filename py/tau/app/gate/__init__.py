"""Resource-oriented gate actions (`gate.plan`, `gate.check`)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from tau.contracts.git import Git
from tau.domain.gate import GatePlan, GateTier, plan_gate
from tau.domain.prepush_gate import (
    PrePushConfig,
    PrePushConfigError,
    PrePushGateReport,
    PrePushPlan,
    WorktreeVerification,
    derive_checks_from_mise_toml,
    parse_prepush_config_json,
    parse_prepush_config_toml,
    plan_prepush_checks,
    verify_detached_worktree,
)

__all__ = ["check", "plan"]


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


def check(
    changed_files: Sequence[str] = (),
    *,
    config_path: Path | None = None,
    mise_toml_path: Path | None = None,
    worktree: Path | None = None,
    pinned_sha: str | None = None,
    git: Git,
) -> PrePushGateReport:
    """Plan CI-derived pre-push checks and verify a clean detached worktree (#723, #727, #729)."""
    if config_path is not None and mise_toml_path is not None:
        raise PrePushConfigError("specify at most one of --config or --mise-toml")
    if worktree is not None and pinned_sha is None:
        raise PrePushConfigError("--worktree requires --pinned-sha")
    if config_path is None and mise_toml_path is None and pinned_sha is None and not changed_files:
        raise PrePushConfigError(
            "provide changed files with a check config, or --pinned-sha to verify a worktree"
        )

    cfg = _load_config(config_path, mise_toml_path, worktree, bool(changed_files))
    computed_plan: PrePushPlan | None = (
        plan_prepush_checks(changed_files, cfg) if cfg is not None else None
    )
    verification: WorktreeVerification | None = None
    if pinned_sha is not None:
        state = git.worktree_state(worktree or Path.cwd())
        verification = verify_detached_worktree(state, pinned_sha=pinned_sha)
    return PrePushGateReport(plan=computed_plan, worktree=verification)
