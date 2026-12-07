"""Executable Z3 formal model for Software Channel inheritance and Context precedence."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import z3


def _resolve(
    has_ctx: object,
    ctx_val: object,
    has_chan: object,
    chan_val: object,
    parent_val: object,
) -> object:
    return z3.If(has_ctx, ctx_val, z3.If(has_chan, chan_val, parent_val))


def test_channel_precedence_and_totality_proven() -> None:
    """Prove Context > Alpha > Beta > Stable precedence for all boolean assignments."""
    stable_val = z3.Bool("stable_val")
    has_beta, beta_val = z3.Bool("has_beta"), z3.Bool("beta_val")
    has_alpha, alpha_val = z3.Bool("has_alpha"), z3.Bool("alpha_val")
    has_ctx, ctx_val = z3.Bool("has_ctx"), z3.Bool("ctx_val")

    beta_eff = z3.If(has_beta, beta_val, stable_val)
    alpha_eff = _resolve(has_ctx, ctx_val, has_alpha, alpha_val, beta_eff)

    solver = z3.Solver()
    # Try to find a counterexample where Context is set, yet alpha_eff != ctx_val.
    solver.add(has_ctx, alpha_eff != ctx_val)
    assert solver.check() == z3.unsat

    # Try to find a counterexample where Context is unset, Alpha is set, yet alpha_eff != alpha_val.
    solver.reset()
    solver.add(z3.Not(has_ctx), has_alpha, alpha_eff != alpha_val)
    assert solver.check() == z3.unsat

    # Try to find a counterexample where Context & Alpha are unset, Beta is set, yet != beta_val.
    solver.reset()
    solver.add(z3.Not(has_ctx), z3.Not(has_alpha), has_beta, alpha_eff != beta_val)
    assert solver.check() == z3.unsat

    # Try to find a counterexample where all overrides are unset, yet alpha_eff != stable_val.
    solver.reset()
    solver.add(z3.Not(has_ctx), z3.Not(has_alpha), z3.Not(has_beta), alpha_eff != stable_val)
    assert solver.check() == z3.unsat


def test_seeded_precedence_bug_yields_counterexample() -> None:
    """Verify Z3 catches a broken precedence order (Channel overriding Context) with a model."""
    stable_val = z3.Bool("stable_val")
    has_alpha, alpha_val = z3.Bool("has_alpha"), z3.Bool("alpha_val")
    has_ctx, ctx_val = z3.Bool("has_ctx"), z3.Bool("ctx_val")

    # Seeded bug: alpha checked BEFORE context!
    buggy_eff = z3.If(has_alpha, alpha_val, z3.If(has_ctx, ctx_val, stable_val))

    solver = z3.Solver()
    solver.add(has_ctx, buggy_eff != ctx_val)
    assert solver.check() == z3.sat
    model = solver.model()
    assert z3.is_true(model[has_alpha])
    assert z3.is_true(model[has_ctx])


def test_channel_inheritance_acyclicity() -> None:
    """Prove strict topological ordering (rank(child) > rank(parent)) exists for alpha->beta->stable
    and fails (UNSAT) when a cycle is introduced.
    """
    rank_stable, rank_beta, rank_alpha = z3.Ints("rank_stable rank_beta rank_alpha")

    valid = z3.Solver()
    valid.add(rank_beta > rank_stable, rank_alpha > rank_beta)
    assert valid.check() == z3.sat

    cyclic = z3.Solver()
    cyclic.add(rank_beta > rank_stable, rank_alpha > rank_beta, rank_stable > rank_alpha)
    assert cyclic.check() == z3.unsat
