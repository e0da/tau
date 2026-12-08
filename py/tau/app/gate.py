from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

from tau.adapters.gate_lock import (
    DEFAULT_GATE_DIR,
    acquire_gate_lock,
    git_tree_sha,
    load_verdict,
    now_utc_iso,
    save_verdict,
    spawn_background_gate,
)
from tau.app.mutation import run_mutation_suite
from tau.contracts.gate import GateVerdict
from tau.contracts.mutation import OPERATOR_VERSION, MutationOptions
from tau.domain.gate import build_verdict, verdict_allows_push


def start_gate_background(root: Path, gate_dir: Path | None = None) -> tuple[str, int]:
    """Post-commit hook entry: start background gate for current HEAD tree."""
    resolved_dir = gate_dir or DEFAULT_GATE_DIR
    tree = git_tree_sha(root)
    pid = spawn_background_gate(root, tree, resolved_dir)
    return tree, pid


def run_gate_for_tree(
    root: Path,
    tree_sha: str | None = None,
    gate_dir: Path | None = None,
    diff_base: str = "main",
) -> GateVerdict:
    """Acquire machine lock, run tau mut for tree_sha, and record D-094 verdict."""
    resolved_dir = gate_dir or DEFAULT_GATE_DIR
    target_tree = tree_sha or git_tree_sha(root)
    lock_path = resolved_dir / "gate.lock"
    store_dir = resolved_dir / "verdicts"
    with acquire_gate_lock(lock_path, target_tree, on_wait=sys.stderr):
        existing = load_verdict(store_dir, target_tree)
        if existing is not None and existing.status in ("passed", "failed"):
            return existing
        report = run_mutation_suite(
            test_path=root / "py" / "tests",
            target_dir=root / "py" / "tau" / "domain",
            module_prefix="tau.domain.",
            options=MutationOptions(
                cache_path=resolved_dir / "mut-cache.json",
                diff_base=diff_base,
                repo_root=root,
                telemetry_path=resolved_dir / "runs.jsonl",
            ),
        )
        status = "passed" if report.survived == 0 else "failed"
        verdict = build_verdict(
            tree_sha=target_tree,
            status=status,
            engine_version=OPERATOR_VERSION,
            run_id=f"mutrun_{uuid4().hex[:12]}",
            at_utc=now_utc_iso(),
            counts=(report.killed, report.survived),
        )
        save_verdict(store_dir, verdict)
        return verdict


def check_gate_for_push(
    root: Path,
    gate_dir: Path | None = None,
    tree_sha: str | None = None,
) -> tuple[bool, GateVerdict | None]:
    """Pre-push entry: read verdict for HEAD tree, waiting if a background gate holds the lock."""
    resolved_dir = gate_dir or DEFAULT_GATE_DIR
    target_tree = tree_sha or git_tree_sha(root)
    store_dir = resolved_dir / "verdicts"
    verdict = load_verdict(store_dir, target_tree)
    if verdict_allows_push(verdict, target_tree):
        return True, verdict
    # Wait on lock in case a background gate is currently running for this tree
    with acquire_gate_lock(resolved_dir / "gate.lock", target_tree, on_wait=sys.stderr):
        verdict = load_verdict(store_dir, target_tree)
        return verdict_allows_push(verdict, target_tree), verdict
