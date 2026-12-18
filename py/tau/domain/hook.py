"""Pure lefthook bridge for agent-harness hook events (#538)."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_HARNESS = "claude"
CLAUDE_BLOCK_EXIT = 2


@dataclass(frozen=True, slots=True)
class HookResult:
    """Exit code and streams returned by `tau hook <event>`."""

    exit_code: int
    stdout: str
    stderr: str


def lefthook_name(event: str, *, harness: str = DEFAULT_HARNESS) -> str:
    """Compose the lefthook hook name for a harness and event."""
    return f"{harness}-{event}"


def bridge_result(
    status: int,
    stdout: str,
    stderr: str,
    *,
    harness: str = DEFAULT_HARNESS,
) -> HookResult:
    """Map lefthook's exit code and streams to the harness's hook contract.

    Lefthook exits 1 on a failing job, while Claude Code blocks only on exit 2.
    On failure, route the failing job's message to stderr and suppress stdout.
    """
    if status == 0:
        return HookResult(exit_code=0, stdout=stdout, stderr=stderr)
    exit_code = CLAUDE_BLOCK_EXIT if harness == DEFAULT_HARNESS and status == 1 else status
    reason = stderr or stdout
    return HookResult(exit_code=exit_code, stdout="", stderr=reason)
