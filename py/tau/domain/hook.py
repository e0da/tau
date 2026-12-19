"""Pure lefthook bridge for agent-harness hook events (#538)."""

from __future__ import annotations

from dataclasses import dataclass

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
    """Exit code and streams returned by `tau harness-hook run <event>`."""

    exit_code: int
    stdout: str
    stderr: str


def lefthook_name(event: str) -> str:
    """Return the canonical event-named lefthook hook group."""
    return event.strip()


def bridge_result(
    status: int,
    stdout: str,
    stderr: str,
    *,
    mapped_status: int | None = None,
) -> HookResult:
    """Map lefthook's exit code and streams to a harness-neutral hook result.

    Missing lefthook config or a missing target hook fails open (exit 0) with a
    clear stderr message so unconfigured repos are not deadlocked (#538).
    On a real gate failure, route the failing job's message to stderr and
    suppress stdout, using `mapped_status` when provided by the harness adapter.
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
    exit_code = status if mapped_status is None else mapped_status
    reason = stderr or stdout
    return HookResult(exit_code=exit_code, stdout="", stderr=reason)
