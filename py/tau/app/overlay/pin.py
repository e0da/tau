"""Overlay pin actions (`overlay.pin.check`, `overlay.pin.sync`)."""

from __future__ import annotations

import sys
from pathlib import Path

from tau.adapters.overlay_fs import collect_overlay_pin_files, write_overlay_files_atomically
from tau.contracts.process import Process
from tau.domain.overlay_pin import (
    check_overlay_pins,
    is_full_sha,
    parse_ls_remote_tag_sha,
    rewrite_overlay_pins,
)
from tau.domain.release import parse_release_tag

TAU_REMOTE_URL = "https://github.com/e0da/tau.git"


def check(*, root: Path | None = None) -> int:
    """Verify `e0da/tau` pins across workflows, `pyproject.toml`, `uv.lock`, and `mise.toml`."""
    base = root if root is not None else Path.cwd()
    files = collect_overlay_pin_files(base, include_lock_and_mise=True)
    result = check_overlay_pins(files)
    if not result.ok:
        for err in result.errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    tag_note = f" ({result.workflow_tag})" if result.workflow_tag else ""
    pin_target = result.workflow_sha or "pyproject"
    print(f"OK: {len(result.pins)} e0da/tau pin(s) match {pin_target}{tag_note}")
    return 0


def _resolve_tag_sha(tag: str, process: Process) -> str:
    result = process.run(
        [
            "git",
            "ls-remote",
            TAU_REMOTE_URL,
            f"refs/tags/{tag}^{{}}",
            f"refs/tags/{tag}",
        ]
    )
    if result.status != 0:
        raise RuntimeError(
            f"git ls-remote failed for {tag!r}: {result.err.strip() or f'exit {result.status}'}"
        )
    sha = parse_ls_remote_tag_sha(result.out, tag)
    if sha is None:
        raise ValueError(f"Could not resolve tag {tag!r} from {TAU_REMOTE_URL}")
    return sha


def _resolve_sync_target(
    sha: str | None, tag: str | None, process: Process
) -> tuple[str | None, int]:
    error: tuple[str, int] | None = None
    if sha is None and tag is None:
        error = ("provide --tag, --sha, or both.", 2)
    elif tag is not None:
        try:
            parse_release_tag(tag)
        except ValueError as err:
            error = (str(err), 2)
    if error is None and sha is not None and not is_full_sha(sha):
        error = (f"--sha must be a 40-char lowercase hex SHA, got {sha!r}", 2)
    if error is not None:
        print(f"ERROR: {error[0]}", file=sys.stderr)
        return None, error[1]
    if sha is not None:
        return sha, 0
    try:
        return _resolve_tag_sha(tag or "", process), 0
    except (RuntimeError, ValueError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return None, 1


def sync(
    *,
    sha: str | None = None,
    tag: str | None = None,
    root: Path | None = None,
    dry_run: bool = False,
    process: Process,
) -> int:
    """Atomically sync all `e0da/tau` pins in an overlay to `sha` (and optional `tag`)."""
    resolved_sha, err_code = _resolve_sync_target(sha, tag, process)
    if resolved_sha is None:
        return err_code

    base = root if root is not None else Path.cwd()
    files = collect_overlay_pin_files(base, include_lock_and_mise=False)
    if not files:
        print(
            f"ERROR: no overlay workflow or pyproject.toml files found under {base}",
            file=sys.stderr,
        )
        return 1

    rewritten = rewrite_overlay_pins(files, sha=resolved_sha, tag=tag)
    verified = check_overlay_pins(rewritten)
    if not verified.ok:
        for err in verified.errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    changed = [rel for rel, content in rewritten.items() if content != files[rel]]
    if not dry_run:
        write_overlay_files_atomically(base, files, rewritten, changed)
    mode = "DRY-RUN" if dry_run else "SYNCED"
    tag_note = f" ({tag})" if tag else ""
    print(f"[{mode}] {len(changed)} file(s) updated to {resolved_sha}{tag_note}")
    return 0
