"""Overlay pin actions (`overlay.pin.check`, `overlay.pin.sync`)."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path

from tau.contracts.process import Process
from tau.domain.overlay_pin import (
    check_overlay_pins,
    is_full_sha,
    parse_ls_remote_tag_sha,
    rewrite_overlay_pins,
)
from tau.domain.release import parse_release_tag

TAU_REMOTE_URL = "https://github.com/e0da/tau.git"


def _collect_overlay_files(root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.iterdir()):
            if wf.is_file() and wf.suffix in (".yml", ".yaml"):
                rel = wf.relative_to(root).as_posix()
                files[rel] = wf.read_text(encoding="utf-8")
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        files["pyproject.toml"] = pyproject.read_text(encoding="utf-8")
    return files


def check(*, root: Path | None = None) -> int:
    """Verify all `e0da/tau` pins across overlay workflows and `pyproject.toml` agree."""
    base = root if root is not None else Path.cwd()
    files = _collect_overlay_files(base)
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


def _write_files_atomically(
    base: Path,
    originals: Mapping[str, str],
    updated: Mapping[str, str],
    changed: list[str],
) -> None:
    replaced: list[str] = []
    staged: list[Path] = []
    try:
        for rel in changed:
            target = base / rel
            tmp = target.with_name(f".{target.name}.tmp")
            tmp.write_text(updated[rel], encoding="utf-8")
            staged.append(tmp)
            tmp.replace(target)
            staged.pop()
            replaced.append(rel)
    except OSError:
        for tmp in staged:
            tmp.unlink(missing_ok=True)
        for rel in reversed(replaced):
            target = base / rel
            rollback_tmp = target.with_name(f".{target.name}.rollback.tmp")
            rollback_tmp.write_text(originals[rel], encoding="utf-8")
            rollback_tmp.replace(target)
        raise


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
    files = _collect_overlay_files(base)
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
        _write_files_atomically(base, files, rewritten, changed)
    mode = "DRY-RUN" if dry_run else "SYNCED"
    tag_note = f" ({tag})" if tag else ""
    print(f"[{mode}] {len(changed)} file(s) updated to {resolved_sha}{tag_note}")
    return 0
