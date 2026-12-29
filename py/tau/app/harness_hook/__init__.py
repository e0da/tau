"""`harness_hook`: thin lefthook bridge and PreToolUse / SessionStart gates (#538, #550, #551)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from tau.app import maturity as maturity_app
from tau.contracts.harness import Harness
from tau.contracts.process import Process
from tau.domain.harness_safety import (
    evaluate_agent_repo_writes,
    evaluate_hooks_on,
    evaluate_mise_shims,
    extract_write_targets,
)
from tau.domain.hook import HookResult, bridge_result, lefthook_name
from tau.domain.maturity import render_report_table
from tau.domain.pr_hook import evaluate_main_push_gate, evaluate_ready_gate
from tau.domain.spine_gate import classify_outbound_command, evaluate_gate_d


@dataclass(frozen=True, slots=True)
class _CheckContext:
    data: dict[str, object]
    tool_name: str
    command: str
    cwd: Path
    process: Process


def run(
    event: str,
    stdin: bytes,
    harness: Harness,
    *,
    process: Process,
) -> HookResult:
    """Invoke `lefthook run <event>` with stdin passthrough and harness-mapped exit codes."""
    canonical = lefthook_name(harness.normalize_hook_event(event))
    done = process.run(["lefthook", "run", canonical], stdin=stdin)
    return bridge_result(
        done.status,
        done.out,
        done.stderr.decode(errors="replace"),
        mapped_status=harness.map_hook_exit(done.status),
    )


def _git_stdout(process: Process, argv: list[str], *, cwd: Path) -> str | None:
    done = process.run(argv, cwd=cwd)
    if done.status != 0:
        return None
    return done.out.strip() or None


def _env_var(process: Process, name: str, *, cwd: Path) -> str:
    done = process.run(["sh", "-c", f'printf "%s" "${{{name}:-}}"'], cwd=cwd)
    return done.out.strip() if done.status == 0 else ""


def _reason_result(reason: str | None) -> HookResult:
    return HookResult(
        exit_code=1 if reason is not None else 0,
        stdout="",
        stderr=f"{reason}\n" if reason else "",
    )


def _load_deny_patterns(process: Process, *, cwd: Path) -> tuple[tuple[str, ...], str | None]:
    raw_path = _env_var(process, "TAU_OUTBOUND_DENY_LIST", cwd=cwd)
    if not raw_path:
        return (), None
    deny_path = Path(raw_path)
    if not deny_path.is_file():
        return (), f"configured deny-list file not found: {raw_path}"
    try:
        lines = deny_path.read_text(encoding="utf-8").splitlines()
    except OSError as err:
        return (), f"could not read deny-list file: {err}"
    return tuple(lines), None


def _check_outbound_deny(ctx: _CheckContext) -> HookResult:
    if ctx.tool_name and ctx.tool_name != "Bash":
        return HookResult(exit_code=0, stdout="", stderr="")
    remote_url = _git_stdout(ctx.process, ["git", "remote", "get-url", "origin"], cwd=ctx.cwd)
    classified = classify_outbound_command(ctx.command, remote_url=remote_url)
    if classified is None:
        return HookResult(exit_code=0, stdout="", stderr="")
    kind, target_public = classified
    patterns, err = _load_deny_patterns(ctx.process, cwd=ctx.cwd)
    reason = evaluate_gate_d(
        kind=kind,
        target_public=target_public,
        text=ctx.command,
        deny_patterns=patterns,
        deny_list_error=err,
    )
    return _reason_result(reason)


def _check_session_start(ctx: _CheckContext) -> HookResult:
    """Fail-open SessionStart hook: show maturity report, never block session startup."""
    items, errors = maturity_app.report(ctx.cwd, process=ctx.process)
    if errors:
        warning = "; ".join(errors)
        return HookResult(
            exit_code=0,
            stdout="",
            stderr=f"warning: SessionStart maturity report unavailable: {warning}\n",
        )
    return HookResult(exit_code=0, stdout=f"{render_report_table(items)}\n", stderr="")


def _check_ready(ctx: _CheckContext) -> HookResult:
    remote_url = _git_stdout(ctx.process, ["git", "remote", "get-url", "origin"], cwd=ctx.cwd)
    return _reason_result(evaluate_ready_gate(ctx.tool_name, ctx.command, remote_url=remote_url))


def _check_main_push(ctx: _CheckContext) -> HookResult:
    remote_url = _git_stdout(ctx.process, ["git", "remote", "get-url", "origin"], cwd=ctx.cwd)
    branch = _git_stdout(ctx.process, ["git", "symbolic-ref", "--short", "HEAD"], cwd=ctx.cwd)
    return _reason_result(
        evaluate_main_push_gate(
            ctx.tool_name,
            ctx.command,
            remote_url=remote_url,
            current_branch=branch,
        )
    )


def _resolve_agents_root(ctx: _CheckContext) -> Path:
    explicit = ctx.data.get("agents_root")
    if isinstance(explicit, str) and explicit.strip():
        return Path(explicit).expanduser().resolve()
    configured = _env_var(ctx.process, "TAU_AGENTS_ROOT", cwd=ctx.cwd) or _env_var(
        ctx.process, "AGENTS_ROOT", cwd=ctx.cwd
    )
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / "src" / "agents").resolve()


def _check_agent_repo(ctx: _CheckContext) -> HookResult:
    if ctx.tool_name and ctx.tool_name != "Bash":
        return HookResult(exit_code=0, stdout="", stderr="")
    agents_root = _resolve_agents_root(ctx)
    resolved_targets: list[tuple[tuple[str, ...], Path | None]] = []
    for words, target_dir in extract_write_targets(ctx.command, ctx.cwd, home=Path.home()):
        common_raw = _git_stdout(
            ctx.process,
            [
                "git",
                "-C",
                str(target_dir),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            cwd=ctx.cwd,
        )
        common = Path(common_raw).resolve() if common_raw else None
        resolved_targets.append((words, common))
    return _reason_result(evaluate_agent_repo_writes(resolved_targets, agents_root=agents_root))


def _has_lefthook_shim(hooks_dir: Path) -> bool:
    if not hooks_dir.is_dir():
        return False
    for hook_name in ("pre-commit", "pre-push", "commit-msg"):
        hook_file = hooks_dir / hook_name
        if hook_file.is_file() and "lefthook" in hook_file.read_text(
            encoding="utf-8", errors="replace"
        ):
            return True
    return False


def _check_hooks_on(ctx: _CheckContext) -> HookResult:
    top_raw = _git_stdout(ctx.process, ["git", "rev-parse", "--show-toplevel"], cwd=ctx.cwd)
    if not top_raw:
        return HookResult(exit_code=0, stdout="", stderr="")
    repo_root = Path(top_raw)
    hooks_path = _git_stdout(
        ctx.process, ["git", "-C", str(repo_root), "config", "core.hooksPath"], cwd=ctx.cwd
    )
    has_githooks = (repo_root / ".githooks").is_dir()
    has_lefthook_cfg = (repo_root / "lefthook.yml").is_file() or (
        repo_root / "lefthook-local.yml"
    ).is_file()
    lefthook_active = False
    if has_lefthook_cfg and not has_githooks:
        hooks_dir_raw = _git_stdout(
            ctx.process,
            ["git", "-C", str(repo_root), "rev-parse", "--git-path", "hooks"],
            cwd=ctx.cwd,
        )
        if hooks_dir_raw:
            hooks_dir = Path(hooks_dir_raw)
            if not hooks_dir.is_absolute():
                hooks_dir = repo_root / hooks_dir
            lefthook_active = _has_lefthook_shim(hooks_dir)
    return _reason_result(
        evaluate_hooks_on(
            repo_root=repo_root,
            has_githooks_dir=has_githooks,
            hooks_path=hooks_path,
            has_lefthook_config=has_lefthook_cfg,
            git_hooks_dir_has_lefthook=lefthook_active,
        )
    )


def _resolve_shims_dir(ctx: _CheckContext) -> Path:
    explicit = ctx.data.get("shims_dir")
    if isinstance(explicit, str) and explicit.strip():
        return Path(explicit).expanduser()
    mise_data_dir = _env_var(ctx.process, "MISE_DATA_DIR", cwd=ctx.cwd)
    if mise_data_dir:
        return Path(mise_data_dir).expanduser() / "shims"
    home_raw = _env_var(ctx.process, "HOME", cwd=ctx.cwd)
    base_home = Path(home_raw) if home_raw else Path.home()
    return base_home / ".local" / "share" / "mise" / "shims"


def _check_mise_shims(ctx: _CheckContext) -> HookResult:
    shims_dir = _resolve_shims_dir(ctx)
    path_value = _env_var(ctx.process, "PATH", cwd=ctx.cwd)
    return _reason_result(
        evaluate_mise_shims(
            path_value=path_value,
            shims_dir=shims_dir,
            shims_dir_exists=shims_dir.is_dir(),
        )
    )


_GATE_HANDLERS: dict[str, Callable[[_CheckContext], HookResult]] = {
    "session-start": _check_session_start,
    "outbound-deny": _check_outbound_deny,
    "ready": _check_ready,
    "main-push": _check_main_push,
    "agent-repo": _check_agent_repo,
    "hooks-on": _check_hooks_on,
    "mise-shims": _check_mise_shims,
}


def check(gate: str, raw: str, *, process: Process) -> HookResult:
    """Evaluate one named harness-hook gate."""
    data = cast(dict[str, object], json.loads(raw)) if raw.strip() else {}
    tool_name = str(data.get("tool_name") or "")
    tool_input = data.get("tool_input")
    command = (
        str(cast(dict[str, object], tool_input).get("command") or "")
        if isinstance(tool_input, dict)
        else ""
    )
    cwd_raw = data.get("cwd")
    cwd = Path(str(cwd_raw)) if isinstance(cwd_raw, str) and cwd_raw else Path.cwd()
    handler = _GATE_HANDLERS.get(gate)
    if handler is None:
        return HookResult(exit_code=2, stdout="", stderr=f"Unknown harness-hook gate: {gate!r}\n")
    return handler(
        _CheckContext(data=data, tool_name=tool_name, command=command, cwd=cwd, process=process)
    )
