from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from tau.adapters.gate_lock import (
    DEFAULT_GATE_DIR,
    acquire_gate_lock,
    export_tree_to_tempdir,
    git_tree_sha,
    has_mutable_changes,
    load_verdict,
    now_utc_iso,
    repo_cache_dir,
    resolve_diff_base,
    run_mut_in_exported_tree,
    save_verdict,
    spawn_background_gate,
)
from tau.contracts.gate import GateVerdict
from tau.contracts.mutation import OPERATOR_VERSION, MutationReport
from tau.domain.gate import build_verdict, parse_pre_push_ranges, verdict_allows_push

MutRunner = Callable[[Path, Path], MutationReport]


def start_gate_background(root: Path, gate_dir: Path | None = None) -> tuple[str, int]:
    """Post-commit hook entry: start background gate for current HEAD tree."""
    resolved_dir = gate_dir or DEFAULT_GATE_DIR
    tree = git_tree_sha(root)
    pid = spawn_background_gate(root, tree, resolved_dir)
    return tree, pid


def _default_runner(
    exported_tree: Path, repo_dir: Path, diff_base: str | None = None
) -> tuple[MutationReport, tuple[str, ...]]:
    ok, total, killed, survived, surv_names = run_mut_in_exported_tree(
        exported_tree, repo_dir, diff_base=diff_base
    )
    if not ok:
        return (
            MutationReport(
                total=1,
                killed=0,
                survived=1,
                no_coverage=0,
                cached=0,
                duration_ms=0.0,
                survivors=(),
            ),
            ("baseline or mutation runner failed",),
        )
    return (
        MutationReport(
            total=total,
            killed=killed,
            survived=survived,
            no_coverage=0,
            cached=0,
            duration_ms=0.0,
            survivors=(),
        ),
        surv_names,
    )


def run_gate_for_tree(
    root: Path,
    tree_sha: str | None = None,
    gate_dir: Path | None = None,
    force: bool = False,
    runner: MutRunner | None = None,
    remote_sha: str | None = None,
) -> GateVerdict:
    """Acquire machine lock, export exact tree_sha, run tau mut, and record D-094 verdict."""
    resolved_dir = gate_dir or DEFAULT_GATE_DIR
    target_tree = git_tree_sha(root, tree_sha) if tree_sha else git_tree_sha(root)
    r_dir = repo_cache_dir(resolved_dir, root)
    store_dir = r_dir / "verdicts"
    diff_base = resolve_diff_base(root, remote_sha=remote_sha)

    with acquire_gate_lock(resolved_dir / "gate.lock", target_tree, on_wait=sys.stderr):
        existing = load_verdict(store_dir, target_tree)
        if not force and existing is not None and existing.status == "passed":
            return existing
        with export_tree_to_tempdir(root, target_tree) as exported:
            if runner is not None:
                report, surv_names = runner(exported, r_dir), ()
            else:
                report, surv_names = _default_runner(exported, r_dir, diff_base=diff_base)
        passed = report.survived == 0 and (report.total == 0 or report.killed > 0)
        status = "passed" if passed else "failed"
        verdict = replace(
            build_verdict(
                tree_sha=target_tree,
                status=status,
                engine_version=OPERATOR_VERSION,
                run_id=f"mutrun_{uuid4().hex[:12]}",
                at_utc=now_utc_iso(),
                counts=(report.killed, report.survived),
            ),
            survivors=surv_names,
        )
        save_verdict(store_dir, verdict)
        return verdict


def check_gate_for_push(
    root: Path,
    gate_dir: Path | None = None,
    tree_sha: str | None = None,
    stdin_text: str | None = None,
) -> tuple[bool, GateVerdict | None]:
    """Pre-push entry: judge each pushed ref's tree (or HEAD), waiting if gate holds lock."""
    resolved_dir = gate_dir or DEFAULT_GATE_DIR
    store_dir = repo_cache_dir(resolved_dir, root) / "verdicts"
    targets: list[tuple[str, str, str | None]] = (
        [
            (local, git_tree_sha(root, local), remote)
            for local, remote in parse_pre_push_ranges(stdin_text)
        ]
        if stdin_text is not None and stdin_text.strip()
        else [
            (
                tree_sha or "HEAD",
                git_tree_sha(root, tree_sha) if tree_sha else git_tree_sha(root),
                None,
            )
        ]
    )
    last_verdict: GateVerdict | None = None
    for local_ref, t_sha, remote_sha in targets:
        diff_base = resolve_diff_base(root, remote_sha=remote_sha, target_ref=local_ref)
        if not has_mutable_changes(root, diff_base, target_ref=local_ref):
            last_verdict = build_verdict(
                tree_sha=t_sha,
                status="passed",
                engine_version=OPERATOR_VERSION,
                run_id=f"mutrun_{uuid4().hex[:12]}",
                at_utc=now_utc_iso(),
                counts=(0, 0),
            )
            continue
        verdict = load_verdict(store_dir, t_sha)
        if not verdict_allows_push(verdict, t_sha):
            with acquire_gate_lock(resolved_dir / "gate.lock", t_sha, on_wait=sys.stderr):
                verdict = load_verdict(store_dir, t_sha)
        last_verdict = verdict
        if not verdict_allows_push(verdict, t_sha):
            return False, verdict
    return True, last_verdict
