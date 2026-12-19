"""`harness_hook`: thin lefthook bridge and PreToolUse / SessionStart gates (#538, #550, #551)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from tau.app import maturity as maturity_app
from tau.contracts.harness import Harness
from tau.contracts.process import Process
from tau.domain.hook import HookResult, bridge_result, lefthook_name
from tau.domain.maturity import render_report_table
from tau.domain.pr_hook import evaluate_main_push_gate, evaluate_ready_gate
from tau.domain.spine_gate import classify_outbound_command, evaluate_gate_d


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


def _check_outbound_deny(
    tool_name: str,
    command: str,
    *,
    cwd: Path,
    remote_url: str | None,
    process: Process,
) -> HookResult:
    if tool_name and tool_name != "Bash":
        return HookResult(exit_code=0, stdout="", stderr="")
    classified = classify_outbound_command(command, remote_url=remote_url)
    if classified is None:
        return HookResult(exit_code=0, stdout="", stderr="")
    kind, target_public = classified
    patterns, err = _load_deny_patterns(process, cwd=cwd)
    reason = evaluate_gate_d(
        kind=kind,
        target_public=target_public,
        text=command,
        deny_patterns=patterns,
        deny_list_error=err,
    )
    if reason is not None:
        return HookResult(exit_code=1, stdout="", stderr=f"{reason}\n")
    return HookResult(exit_code=0, stdout="", stderr="")


def _check_session_start(*, cwd: Path, process: Process) -> HookResult:
    """Fail-open SessionStart hook: show maturity report, never block session startup."""
    items, errors = maturity_app.report(cwd, process=process)
    if errors:
        warning = "; ".join(errors)
        return HookResult(
            exit_code=0,
            stdout="",
            stderr=f"warning: SessionStart maturity report unavailable: {warning}\n",
        )
    return HookResult(exit_code=0, stdout=f"{render_report_table(items)}\n", stderr="")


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
    if gate == "session-start":
        return _check_session_start(cwd=cwd, process=process)
    remote_url = _git_stdout(process, ["git", "remote", "get-url", "origin"], cwd=cwd)
    if gate == "outbound-deny":
        return _check_outbound_deny(
            tool_name, command, cwd=cwd, remote_url=remote_url, process=process
        )
    reason: str | None
    if gate == "ready":
        reason = evaluate_ready_gate(tool_name, command, remote_url=remote_url)
    elif gate == "main-push":
        branch = _git_stdout(process, ["git", "symbolic-ref", "--short", "HEAD"], cwd=cwd)
        reason = evaluate_main_push_gate(
            tool_name,
            command,
            remote_url=remote_url,
            current_branch=branch,
        )
    else:
        return HookResult(exit_code=2, stdout="", stderr=f"Unknown harness-hook gate: {gate!r}\n")
    return HookResult(
        exit_code=1 if reason is not None else 0, stdout="", stderr=f"{reason}\n" if reason else ""
    )
