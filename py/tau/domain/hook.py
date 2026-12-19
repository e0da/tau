"""Pure lefthook bridge for agent-harness hook events (#538)."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_HARNESS = "claude"
CLAUDE_BLOCK_EXIT = 2

_FAIL_OPEN_MARKERS = (
    "doesn't exist in the config",
    "no config files with names",
    "not a git repository",
)


def _is_missing_config_or_hook(stdout: str, stderr: str) -> bool:
    combined = f"{stderr}\n{stdout}".lower()
    return any(marker in combined for marker in _FAIL_OPEN_MARKERS)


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
    Missing lefthook config or a missing target hook fails open (exit 0) with a
    clear stderr message so unconfigured repos are not deadlocked (#538).
    On a real gate failure, route the failing job's message to stderr and
    suppress stdout.
    """
    if _is_missing_config_or_hook(stdout, stderr):
        detail = (stderr or stdout).strip()
        return HookResult(
            exit_code=0,
            stdout="",
            stderr=f"tau harness-hook: failing open ({detail})\n",
        )
    if status == 0:
        return HookResult(exit_code=0, stdout=stdout, stderr=stderr)
    exit_code = CLAUDE_BLOCK_EXIT if harness == DEFAULT_HARNESS and status == 1 else status
    reason = stderr or stdout
    return HookResult(exit_code=exit_code, stdout="", stderr=reason)
