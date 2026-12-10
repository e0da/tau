"""Naming and trailer text for a failed git hook command's kept log."""

from __future__ import annotations

from datetime import datetime

from tau.contracts.git_hook import HookSite


def log_name(name: str, at: datetime) -> str:
    return f"{at:%Y%m%dT%H%M%S.%fZ}-{name}.log"


def trailer(status: int, site: HookSite, *, output: bytes) -> bytes:
    """One line after the output, never joined to an output line that has no final newline."""
    lead = b"\n" if output and not output.endswith(b"\n") else b""
    line = (
        f"exit {status} at {site.at:%Y-%m-%dT%H:%M:%SZ} in {site.worktree}"
        f" on {site.branch or 'detached'}, head {site.head or 'none'}, uptime {site.uptime}\n"
    )
    return lead + line.encode()
