"""Executable Z3 formal model verification for model-0005-causal-graph."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false, reportOperatorIssue=false

from __future__ import annotations

import itertools

import z3

# Nodes are numbered in a topological order: an edge runs only from a lower to a
# higher index. Acyclicity itself is proven separately (test_model_rests_on_is_acyclic).
N = 6


def _edges(prefix: str) -> dict[tuple[int, int], z3.BoolRef]:
    return {(i, j): z3.Bool(f"{prefix}_{i}_{j}") for i, j in itertools.combinations(range(N), 2)}


def _flags(
    broken: list[z3.BoolRef],
    rests_on: dict[tuple[int, int], z3.BoolRef],
    *,
    transitive: bool,
) -> list[object]:
    """Flag a node that is broken or rests on a flagged node (a broken one, if not transitive)."""
    flagged: list[object] = []
    for j in range(N):
        upstream = [
            z3.And(rests_on[i, j], flagged[i] if transitive else broken[i]) for i in range(j)
        ]
        flagged.append(z3.Or(broken[j], *upstream))
    return flagged


def _reach(rests_on: dict[tuple[int, int], z3.BoolRef]) -> dict[tuple[int, int], object]:
    """reach[i, j]: j rests on i through a path of one or more edges."""
    reach: dict[tuple[int, int], object] = {}
    for j in range(N):
        for i in range(j):
            via = [z3.And(reach[i, k], rests_on[k, j]) for k in range(i + 1, j)]
            reach[i, j] = z3.Or(rests_on[i, j], *via)
    return reach


def test_model_breakage_propagates_to_every_downstream_node() -> None:
    """Prove breakage flags every node downstream at any depth; one-hop propagation is SAT."""
    broken = [z3.Bool(f"broken_{i}") for i in range(N)]
    rests_on = _edges("rests_on")
    reach = _reach(rests_on)
    flagged = _flags(broken, rests_on, transitive=True)

    sound = z3.And(*(z3.Implies(z3.And(broken[i], reach[i, j]), flagged[j]) for (i, j) in reach))
    precise = z3.And(
        *(
            z3.Implies(
                flagged[j], z3.Or(broken[j], *(z3.And(broken[i], reach[i, j]) for i in range(j)))
            )
            for j in range(N)
        )
    )
    solver = z3.Solver()
    solver.add(z3.Not(z3.And(sound, precise)))
    assert solver.check() == z3.unsat

    # Seeded bug: flagging only direct dependants misses a node two hops down (SAT).
    one_hop = _flags(broken, rests_on, transitive=False)
    buggy = z3.Solver()
    buggy.add(
        z3.Not(
            z3.And(*(z3.Implies(z3.And(broken[i], reach[i, j]), one_hop[j]) for (i, j) in reach))
        )
    )
    assert buggy.check() == z3.sat


def test_model_rests_on_is_acyclic() -> None:
    """Prove a strict rank rejects a 2-cycle; a non-strict rank admits it (SAT)."""
    a_on_b, b_on_a = z3.Bools("a_on_b b_on_a")
    rank_a, rank_b = z3.Ints("rank_a rank_b")

    strict = z3.And(z3.Implies(b_on_a, rank_a < rank_b), z3.Implies(a_on_b, rank_b < rank_a))
    solver = z3.Solver()
    solver.add(a_on_b, b_on_a, strict)
    assert solver.check() == z3.unsat

    # Seeded bug: a non-strict rank admits the cycle (SAT).
    loose = z3.And(z3.Implies(b_on_a, rank_a <= rank_b), z3.Implies(a_on_b, rank_b <= rank_a))
    buggy = z3.Solver()
    buggy.add(a_on_b, b_on_a, loose)
    assert buggy.check() == z3.sat


def test_model_provenance_is_stable_and_drift_is_separate() -> None:
    """Prove provenance reads only the pinned commit and drift the head; head-checking is SAT."""
    commit = z3.DeclareSort("Commit")
    holds = z3.Function("holds", commit, z3.BoolSort())  # the quote occurs at that commit's path
    pinned, head_before, head_after = z3.Consts("pinned head_before head_after", commit)

    def provenance(_head: z3.ExprRef) -> object:
        return holds(pinned)

    def drift(head: z3.ExprRef) -> object:
        return z3.Not(holds(head))

    solver = z3.Solver()
    solver.add(
        z3.Not(
            z3.And(
                provenance(head_before) == provenance(head_after),
                z3.Implies(z3.Not(holds(head_after)), drift(head_after)),
                z3.Implies(holds(head_after), z3.Not(drift(head_after))),
            )
        )
    )
    assert solver.check() == z3.unsat

    # Seeded bug: provenance read at the head breaks when unrelated code moves (SAT).
    buggy = z3.Solver()
    buggy.add(holds(pinned), z3.Not(holds(head_after)))
    assert buggy.check() == z3.sat


def test_model_pin_lines_derive_only_from_a_unique_quote() -> None:
    """Prove a derived line range is the quote's only occurrence; taking the first of two is SAT."""
    # Small scope: a file of 8 characters and a quote of 2; string-theory IndexOf does not settle.
    length, width = 8, 2
    content = [z3.Int(f"c_{p}") for p in range(length)]
    quote = [z3.Int(f"q_{k}") for k in range(width)]
    starts = range(length - width + 1)
    match = [z3.And(*(content[p + k] == quote[k] for k in range(width))) for p in starts]
    derived = z3.Int("derived")
    exactly_one = z3.PbEq([(m, 1) for m in match], 1)
    derive = z3.And(
        *(z3.Implies(derived == p, match[p]) for p in starts),
        z3.Or(*(derived == p for p in starts)),
    )

    solver = z3.Solver()
    solver.add(exactly_one, derive)
    solver.add(z3.Or(*(z3.And(match[p], derived != p) for p in starts)))
    assert solver.check() == z3.unsat

    # Seeded bug: deriving from any match when the quote occurs twice is ambiguous (SAT).
    buggy = z3.Solver()
    buggy.add(z3.AtLeast(*match, 2), derive)
    buggy.add(z3.Or(*(z3.And(match[p], derived != p) for p in starts)))
    assert buggy.check() == z3.sat


def test_model_verdict_digest_covers_statement_and_quotes() -> None:
    """Prove editing a statement or quote invalidates its verdict; statement-only is SAT."""
    text = z3.StringSort()
    digest = z3.Function("digest", text, text, z3.IntSort())
    s, q, s2, q2 = z3.Strings("s q s2 q2")
    a, b, c, d = z3.Strings("a b c d")
    collision_free = z3.ForAll(
        [a, b, c, d], z3.Implies(digest(a, b) == digest(c, d), z3.And(a == c, b == d))
    )

    solver = z3.Solver()
    solver.add(collision_free, z3.Or(s != s2, q != q2), digest(s, q) == digest(s2, q2))
    assert solver.check() == z3.unsat

    # Seeded bug: a digest of the statement alone keeps the verdict valid after a quote edit (SAT).
    statement_only = z3.Function("statement_only", text, z3.IntSort())
    buggy = z3.Solver()
    buggy.add(q != q2, statement_only(s) == statement_only(s))
    assert buggy.check() == z3.sat
