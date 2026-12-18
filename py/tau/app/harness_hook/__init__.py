"""`hook.run`: thin bridge from an agent harness hook event to `lefthook run`."""

from __future__ import annotations

from tau.contracts.process import Process
from tau.domain.hook import DEFAULT_HARNESS, HookResult, bridge_result, lefthook_name


def run(
    event: str,
    stdin: bytes,
    *,
    harness: str = DEFAULT_HARNESS,
    process: Process,
) -> HookResult:
    """Invoke `lefthook run <harness>-<event>` with stdin passthrough and map exit codes."""
    done = process.run(["lefthook", "run", lefthook_name(event, harness=harness)], stdin=stdin)
    return bridge_result(
        done.status,
        done.out,
        done.stderr.decode(errors="replace"),
        harness=harness,
    )
