"""`harness_hook`: thin lefthook bridge and PreToolUse gate checks (#538, #535)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from tau.contracts.harness import Harness
from tau.contracts.process import Process
from tau.domain.hook import HookResult, bridge_result, lefthook_name
from tau.domain.pr_hook import evaluate_main_push_gate, evaluate_ready_gate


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


def check(gate: str, raw: str, *, process: Process) -> HookResult:
    """Evaluate one named PreToolUse gate (`ready` or `main-push`) on stdin JSON."""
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
    remote_url = _git_stdout(process, ["git", "remote", "get-url", "origin"], cwd=cwd)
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
    if reason is not None:
        return HookResult(exit_code=1, stdout="", stderr=f"{reason}\n")
    return HookResult(exit_code=0, stdout="", stderr="")
