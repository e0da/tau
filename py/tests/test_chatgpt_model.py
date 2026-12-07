"""Executable Z3 formal model verification for model-0003-chatgpt-export."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import z3


def _account_resource(
    referenced: object,
    fetch_succeeded: object,
    *,
    drop_failed: bool = False,
) -> tuple[object, object]:
    """Map (referenced, fetch_succeeded) -> (recorded_fetched, recorded_omitted)."""
    fetched = z3.And(referenced, fetch_succeeded)
    omitted = z3.BoolVal(False) if drop_failed else z3.And(referenced, z3.Not(fetch_succeeded))
    return fetched, omitted


def test_model_dag_3node_cycle_breaks_strict_depth_ordering() -> None:
    """Prove no 3-node cycle satisfies strict depth ordering; non-strict admits a cycle."""
    da, db, dc = z3.Ints("da db dc")
    # Strict parent-depth invariant along a -> b -> c -> a is UNSAT (no cycle possible).
    acyclic_solver = z3.Solver()
    acyclic_solver.add(da >= 0, db >= 0, dc >= 0)
    acyclic_solver.add(db < da, dc < db, da < dc)
    assert acyclic_solver.check() == z3.unsat

    # Seeded bug: non-strict ordering (<=) admits a 3-node cycle (SAT counterexample).
    buggy_solver = z3.Solver()
    buggy_solver.add(da >= 0, db >= 0, dc >= 0)
    buggy_solver.add(db <= da, dc <= db, da <= dc)
    assert buggy_solver.check() == z3.sat


def test_model_loss_aware_resource_transition_and_seeded_silent_drop() -> None:
    """Prove resource transition never silently drops items; drop_failed yields SAT."""
    referenced, fetch_ok = z3.Bools("referenced fetch_ok")

    # Correct transition: every referenced resource is either fetched XOR omitted.
    fetched, omitted = _account_resource(referenced, fetch_ok, drop_failed=False)
    solver = z3.Solver()
    solver.add(z3.Not(z3.Implies(referenced, z3.Xor(fetched, omitted))))
    assert solver.check() == z3.unsat

    # Seeded bug: dropping failed fetches produces a SAT counterexample.
    b_fetched, b_omitted = _account_resource(referenced, fetch_ok, drop_failed=True)
    buggy = z3.Solver()
    buggy.add(z3.Not(z3.Implies(referenced, z3.Xor(b_fetched, b_omitted))))
    assert buggy.check() == z3.sat


def test_model_atomic_bundle_state_machine_and_seeded_partial_publish() -> None:
    """Model staging -> rename -> rollback; prove failed staging never publishes."""
    # States: 0=INIT, 1=STAGING, 2=PUBLISHED, 3=ROLLED_BACK
    stage_write_ok, rename_ok = z3.Bools("stage_write_ok rename_ok")

    def _final_state(allow_unverified_rename: bool) -> object:
        if allow_unverified_rename:
            return z3.If(rename_ok, z3.IntVal(2), z3.IntVal(3))
        return z3.If(z3.And(stage_write_ok, rename_ok), z3.IntVal(2), z3.IntVal(3))

    # Correct state machine: PUBLISHED (2) implies stage_write_ok AND rename_ok.
    s_ok = _final_state(allow_unverified_rename=False)
    solver = z3.Solver()
    solver.add(z3.Not(z3.Implies(s_ok == 2, z3.And(stage_write_ok, rename_ok))))
    assert solver.check() == z3.unsat

    # Seeded bug: renaming without verifying stage_write_ok admits partial publish (SAT).
    s_bad = _final_state(allow_unverified_rename=True)
    buggy = z3.Solver()
    buggy.add(z3.Not(z3.Implies(s_bad == 2, z3.And(stage_write_ok, rename_ok))))
    assert buggy.check() == z3.sat
