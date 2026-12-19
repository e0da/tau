"""CI (C4 namespace `ci`): its telemetry, and the one CI entry point (`ci.run`)."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from tau.adapters.ci_stage import run_stage
from tau.adapters.overlay_fs import FsOverlay
from tau.app import repo
from tau.app.ci import check_run, telemetry
from tau.domain.ci_plan import (
    INVALID_CHECK_TASK_EXIT,
    RepoKind,
    plan,
    validate_mise_check_task,
)

__all__ = ["check_run", "run", "telemetry"]

NOT_FOUND_EXIT = 5


def _kind(start: Path, overlay: FsOverlay | None) -> RepoKind | None:
    """An overlay is found first: it may carry tau's own markers (mise.toml, schemas/)."""
    if overlay is not None:
        return RepoKind.OVERLAY
    try:
        repo.get(start)
    except FileNotFoundError:
        return None
    return RepoKind.TAU


def run(
    *,
    kind: RepoKind | None = None,
    start: Path | None = None,
    runner: Callable[[tuple[str, ...]], int] = run_stage,
) -> int:
    """Run the CI plan for the repo at `start`: tau's checks, or an overlay's. Exit 5 if neither."""
    base = start or Path.cwd()
    overlay = FsOverlay.find(base)
    found = kind or _kind(base, overlay)
    if found is None:
        print("ERROR: not inside tau or an overlay (no config/tau.toml here).", file=sys.stderr)
        return NOT_FOUND_EXIT
    if found == RepoKind.OVERLAY and (overlay is not None or start is not None):
        root = overlay.root if overlay is not None else base
        mise_path = root / "mise.toml"
        toml_text = mise_path.read_text(encoding="utf-8") if mise_path.is_file() else None
        error = validate_mise_check_task(toml_text)
        if error is not None:
            print(f"ERROR: {error}", file=sys.stderr)
            return INVALID_CHECK_TASK_EXIT
    for stage in plan(found):
        print(f"== {stage.name}: {' '.join(stage.argv)}", flush=True)
        code = runner(stage.argv)
        if code:
            return code
    return 0
