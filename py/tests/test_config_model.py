"""Executable Z3 formal model verification for model-0004-config-precedence."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false, reportOperatorIssue=false

from __future__ import annotations

import z3


def _resolve_tiers(
    tiers: tuple[tuple[object, object], ...],
    default_val: object,
) -> object:
    """Resolve ordered (present, value) tiers from highest to lowest precedence."""
    acc: object = default_val
    for present, value in reversed(tiers):
        acc = z3.If(present, value, acc)
    return acc


def test_model_config_5tier_strict_precedence() -> None:
    """Prove Context > Override > Env > File > Default; swapped Env/File yields SAT."""
    has_ctx, has_ovr, has_env, has_file = z3.Bools("has_ctx has_ovr has_env has_file")
    v_ctx, v_ovr, v_env, v_file, v_def = z3.Ints("v_ctx v_ovr v_env v_file v_def")

    res = _resolve_tiers(
        ((has_ctx, v_ctx), (has_ovr, v_ovr), (has_env, v_env), (has_file, v_file)),
        v_def,
    )
    spec_ok = z3.And(
        z3.Implies(has_ctx, res == v_ctx),
        z3.Implies(z3.And(z3.Not(has_ctx), has_ovr), res == v_ovr),
        z3.Implies(z3.And(z3.Not(has_ctx), z3.Not(has_ovr), has_env), res == v_env),
        z3.Implies(
            z3.And(z3.Not(has_ctx), z3.Not(has_ovr), z3.Not(has_env), has_file),
            res == v_file,
        ),
        z3.Implies(
            z3.And(z3.Not(has_ctx), z3.Not(has_ovr), z3.Not(has_env), z3.Not(has_file)),
            res == v_def,
        ),
    )
    solver = z3.Solver()
    solver.add(z3.Not(spec_ok))
    assert solver.check() == z3.unsat

    # Seeded bug: File shadowing Env violates precedence (SAT counterexample).
    bad = _resolve_tiers(
        ((has_ctx, v_ctx), (has_ovr, v_ovr), (has_file, v_file), (has_env, v_env)),
        v_def,
    )
    buggy = z3.Solver()
    buggy.add(z3.Not(has_ctx), z3.Not(has_ovr), has_env, has_file, bad != v_env)
    assert buggy.check() == z3.sat


def test_model_derived_value_coherence_under_context_scope() -> None:
    """Prove derived keys recompute against active base unless explicitly overridden."""
    has_base_ctx, has_derived_ovr = z3.Bools("has_base_ctx has_derived_ovr")
    base_def, base_ctx, derived_ovr = z3.Ints("base_def base_ctx derived_ovr")

    resolved_base = z3.If(has_base_ctx, base_ctx, base_def)

    def _resolve_derived(*, eager_stale_default: bool) -> object:
        default_derived = (base_def + 100) if eager_stale_default else (resolved_base + 100)
        return z3.If(has_derived_ovr, derived_ovr, default_derived)

    # Correct lazy derived resolver: coherent with resolved_base when not overridden.
    good = _resolve_derived(eager_stale_default=False)
    solver = z3.Solver()
    solver.add(
        z3.Not(
            z3.And(
                z3.Implies(has_derived_ovr, good == derived_ovr),
                z3.Implies(z3.Not(has_derived_ovr), good == resolved_base + 100),
            )
        )
    )
    assert solver.check() == z3.unsat

    # Seeded bug: eager default frozen at startup ignores Context override (SAT).
    bad = _resolve_derived(eager_stale_default=True)
    buggy = z3.Solver()
    buggy.add(
        has_base_ctx, z3.Not(has_derived_ovr), base_ctx != base_def, bad != resolved_base + 100
    )
    assert buggy.check() == z3.sat


def test_model_concurrent_task_context_isolation() -> None:
    """Prove Task A Context override cannot leak into Task B; shared global leaks (SAT)."""
    has_ctx_a, has_ctx_b = z3.Bools("has_ctx_a has_ctx_b")
    v_a, v_b, v_base = z3.Ints("v_a v_b v_base")

    def _task_b_view(*, shared_global_bug: bool) -> object:
        if shared_global_bug:
            return z3.If(has_ctx_b, v_b, z3.If(has_ctx_a, v_a, v_base))
        return z3.If(has_ctx_b, v_b, v_base)

    # Correct ContextVar isolation: Task B never sees Task A's context value.
    view_ok = _task_b_view(shared_global_bug=False)
    solver = z3.Solver()
    solver.add(z3.Not(has_ctx_b), has_ctx_a, v_a != v_base, view_ok != v_base)
    assert solver.check() == z3.unsat

    # Seeded bug: shared global mutable context leaks Task A into Task B (SAT).
    view_bad = _task_b_view(shared_global_bug=True)
    buggy = z3.Solver()
    buggy.add(z3.Not(has_ctx_b), has_ctx_a, v_a != v_base, view_bad != v_base)
    assert buggy.check() == z3.sat
