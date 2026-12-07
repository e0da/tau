"""Executable Z3 formal model verification for model-0002-release-pipeline."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import z3


def _gt(
    a: tuple[object, object, object],
    b: tuple[object, object, object],
) -> object:
    am, an, ap = a
    bm, bn, bp = b
    return z3.Or(
        am > bm,  # type: ignore[operator]
        z3.And(am == bm, an > bn),  # type: ignore[operator]
        z3.And(am == bm, an == bn, ap > bp),  # type: ignore[operator]
    )


def test_model_semver_strict_monotonicity_and_ordering() -> None:
    """Prove next(v, major) > next(v, minor) > next(v, patch) > v for all v in N^3."""
    m, n, p = z3.Ints("m n p")
    cur = (m, n, p)
    v_patch = (m, n, p + 1)
    v_minor = (m, n + 1, z3.IntVal(0))
    v_major = (m + 1, z3.IntVal(0), z3.IntVal(0))

    solver = z3.Solver()
    solver.add(m >= 0, n >= 0, p >= 0)
    violation = z3.Not(
        z3.And(
            _gt(v_patch, cur),
            _gt(v_minor, v_patch),
            _gt(v_major, v_minor),
        )
    )
    solver.add(violation)
    assert solver.check() == z3.unsat


def test_model_forward_rollback_preserves_immutability() -> None:
    """Prove forward patch rollback v_rb is strictly greater than v_bad."""
    m, n, p = z3.Ints("m n p")
    v_bad = (m, n, p)
    v_rb = (m, n, p + 1)

    solver = z3.Solver()
    solver.add(m >= 0, n >= 0, p >= 0)
    solver.add(z3.Not(_gt(v_rb, v_bad)))
    assert solver.check() == z3.unsat


def test_model_artifact_formula_digest_consistency() -> None:
    """Prove formula pinning transition preserves sdist digest; stale digest yields SAT."""
    sdist_sha, stale_sha = z3.Ints("sdist_sha stale_sha")

    def _pin_formula_digest(use_stale: bool) -> object:
        return stale_sha if use_stale else sdist_sha

    # Correct transition: formula_sha always equals built sdist_sha.
    solver = z3.Solver()
    solver.add(_pin_formula_digest(use_stale=False) != sdist_sha)
    assert solver.check() == z3.unsat

    # Seeded bug: pinning a stale digest diverges from sdist_sha (SAT counterexample).
    buggy = z3.Solver()
    buggy.add(_pin_formula_digest(use_stale=True) != sdist_sha)
    assert buggy.check() == z3.sat
