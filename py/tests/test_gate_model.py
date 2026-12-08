"""Model 4: Stateful property model for tau gate (commits, locks, verdicts, pushes)."""

from __future__ import annotations

import io
import multiprocessing
import tempfile
import time
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from tau.adapters.gate_lock import (
    acquire_gate_lock,
    load_verdict,
    now_utc_iso,
    save_verdict,
)
from tau.domain.gate import build_verdict, verdict_allows_push


class GateSchedulingMachine(RuleBasedStateMachine):
    """State machine over commits, background gate runs, and pushes."""

    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.store_dir = Path(self._tmp.name) / "verdicts"
        self.trees: list[str] = ["tree_0000"]
        self.head_tree: str = "tree_0000"
        self.expected_passed: set[str] = set()

    def teardown(self) -> None:
        self._tmp.cleanup()

    @rule(suffix=st.integers(min_value=1, max_value=9999))
    def commit(self, suffix: int) -> None:
        new_tree = f"tree_{suffix:04d}"
        if new_tree not in self.trees:
            self.trees.append(new_tree)
        self.head_tree = new_tree

    @rule(passed=st.booleans())
    def run_gate_for_head(self, passed: bool) -> None:
        tree = self.head_tree
        status = "passed" if passed else "failed"
        verdict = build_verdict(
            tree_sha=tree,
            status=status,
            engine_version="v1",
            run_id=f"run_{tree}",
            at_utc=now_utc_iso(),
            counts=(10, 0 if passed else 1),
        )
        save_verdict(self.store_dir, verdict)
        if passed:
            self.expected_passed.add(tree)
        else:
            self.expected_passed.discard(tree)

    @invariant()
    def push_passes_iff_exact_head_tree_passed(self) -> None:
        verdict = load_verdict(self.store_dir, self.head_tree)
        allowed = verdict_allows_push(verdict, self.head_tree)
        assert allowed == (self.head_tree in self.expected_passed)


TestGateScheduling = GateSchedulingMachine.TestCase
TestGateScheduling.settings = settings(max_examples=20, stateful_step_count=15, deadline=None)


def _hold_lock_child(lock_path_str: str, ready_q: multiprocessing.Queue[str]) -> None:
    with acquire_gate_lock(Path(lock_path_str), "tree_holder_1"):
        ready_q.put("locked")
        time.sleep(0.15)


def test_model4_second_gate_waits_and_names_holder(tmp_path: Path) -> None:
    """One gate per machine: second gate waits, names holder, then acquires."""
    lock_path = tmp_path / "gate.lock"
    ctx = multiprocessing.get_context("fork")
    ready_q: multiprocessing.Queue[str] = ctx.Queue()
    proc = ctx.Process(target=_hold_lock_child, args=(str(lock_path), ready_q))
    proc.start()
    try:
        assert ready_q.get(timeout=2.0) == "locked"
        buf = io.StringIO()
        with acquire_gate_lock(lock_path, "tree_waiter_2", on_wait=buf):
            pass
        msg = buf.getvalue()
        assert "waiting on gate held by pid=" in msg
        assert "tree=tree_holder_" in msg
    finally:
        proc.join(timeout=2.0)


def test_model4_private_lock_avoids_self_deadlock(tmp_path: Path) -> None:
    """Nested gate tests using a private lock path do not self-deadlock."""
    outer_lock = tmp_path / "outer.lock"
    inner_lock = tmp_path / "inner.lock"
    with (
        acquire_gate_lock(outer_lock, "tree_outer"),
        acquire_gate_lock(inner_lock, "tree_inner"),
    ):
        pass
