"""Formal Z3 model of the spike-trunk peel state machine (e0da/tau#511).

Models file-level trees as bitvectors over a finite path universe:
- Each bit i represents whether path i has the trunk's version (1) or default's version (0).
- `default` is 0 (all paths at base).
- `trunk` is a non-zero tree T.
- A peel chain P_1, ..., P_k satisfies: default <= P_1 <= ... <= P_k <= trunk (bitwise subset).
"""

# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false

from __future__ import annotations

import z3


def test_git_peel_model_tree_preservation_and_containment() -> None:
    """Extracting a peel from trunk and soft-resetting trunk onto the peel preserves trunk's
    tree and places the peel strictly between base and trunk."""
    solver = z3.Solver()
    n_paths = 8
    base = z3.BitVec("base", n_paths)
    trunk = z3.BitVec("trunk", n_paths)
    mask = z3.BitVec("mask", n_paths)

    # Preconditions: base <= trunk (every bit in base is in trunk), mask selects non-empty
    # subset of (trunk & ~base)
    solver.add((base & ~trunk) == 0)
    remaining = trunk & ~base
    solver.add(mask != 0)
    solver.add((mask & ~remaining) == 0)

    # Operation: peel = base | mask; trunk_after = peel | (trunk & ~peel)
    peel = base | mask
    trunk_after = peel | (trunk & ~peel)

    # Prove negation of invariants is UNSAT:
    # 1. trunk_after == trunk (tree preservation)
    # 2. (base & ~peel) == 0 and (peel & ~trunk) == 0 (peel containment)
    # 3. peel != base (strict progress)
    inv_tree = trunk_after == trunk
    inv_contain = z3.And((base & ~peel) == 0, (peel & ~trunk) == 0)
    inv_progress = peel != base
    solver.add(z3.Not(z3.And(inv_tree, inv_contain, inv_progress)))

    assert solver.check() == z3.unsat


def test_git_peel_model_fix_preserves_trunk_and_updates_peel() -> None:
    """Fixing a peel from trunk updates the peel's selected paths to match trunk without
    altering trunk's tree."""
    solver = z3.Solver()
    n_paths = 8
    peel = z3.BitVec("peel", n_paths)
    trunk = z3.BitVec("trunk", n_paths)
    fix_mask = z3.BitVec("fix_mask", n_paths)

    # On fix_mask paths, peel adopts trunk's bits; elsewhere peel is unchanged.
    peel_after = (peel & ~fix_mask) | (trunk & fix_mask)
    trunk_after = trunk

    # Invariant: peel_after agrees with trunk on fix_mask, and trunk is untouched.
    inv_agrees = (peel_after & fix_mask) == (trunk & fix_mask)
    inv_trunk = trunk_after == trunk
    solver.add(z3.Not(z3.And(inv_agrees, inv_trunk)))

    assert solver.check() == z3.unsat


def test_git_peel_model_sync_drops_merged_peel_and_keeps_unpeeled_diff() -> None:
    """Syncing after top_merged_peel merges into default drops the merged peel's diff and
    retains the unpeeled diff (trunk & ~top_merged_peel) on top of new default."""
    solver = z3.Solver()
    n_paths = 8
    top_merged_peel = z3.BitVec("top_merged_peel", n_paths)
    trunk = z3.BitVec("trunk", n_paths)

    # Precondition: top_merged_peel <= trunk
    solver.add((top_merged_peel & ~trunk) == 0)

    # After merge, default_after == top_merged_peel.
    # Rebase --onto default_after top_merged_peel trunk replays (trunk & ~top_merged_peel)
    # onto default_after.
    default_after = top_merged_peel
    unpeeled = trunk & ~top_merged_peel
    trunk_after = default_after | unpeeled

    # Invariant: trunk_after == trunk, and remaining diff above default_after is unpeeled.
    inv_tree = trunk_after == trunk
    inv_diff = (trunk_after & ~default_after) == unpeeled
    solver.add(z3.Not(z3.And(inv_tree, inv_diff)))

    assert solver.check() == z3.unsat
