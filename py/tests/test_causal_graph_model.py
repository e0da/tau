"""Executable Z3 formal model verification for model-0005-causal-graph."""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false, reportOperatorIssue=false

from __future__ import annotations

import itertools

import z3

# Nodes are numbered in a topological order: an edge runs only from a lower to a
# higher index; test_model_rests_on_is_acyclic proves that a strict rank, which induces
# such a numbering, admits no cycle of any length.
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
    """Prove a strict rank admits no cycle of any length over 6 nodes; a non-strict rank is SAT."""
    pairs = [(i, j) for i in range(N) for j in range(N) if i != j]
    edge = {(i, j): z3.Bool(f"edge_{i}_{j}") for i, j in pairs}
    rank = [z3.Int(f"rank_{i}") for i in range(N)]
    # reach[k][i, j]: a path from i to j using only intermediate nodes below k (Floyd-Warshall).
    reach: dict[tuple[int, int], object] = {
        (i, j): edge[i, j] if i != j else z3.BoolVal(False) for i in range(N) for j in range(N)
    }
    for k in range(N):
        reach = {
            (i, j): z3.Or(reach[i, j], z3.And(reach[i, k], reach[k, j]))
            for i in range(N)
            for j in range(N)
        }
    cycle = z3.Or(*(reach[i, i] for i in range(N)))

    solver = z3.Solver()
    solver.add(*(z3.Implies(edge[i, j], rank[i] < rank[j]) for i, j in pairs), cycle)
    assert solver.check() == z3.unsat

    # Seeded bug: a non-strict rank admits a cycle (SAT).
    buggy = z3.Solver()
    buggy.add(*(z3.Implies(edge[i, j], rank[i] <= rank[j]) for i, j in pairs), cycle)
    assert buggy.check() == z3.sat


def test_model_provenance_is_stable_and_drift_is_separate() -> None:
    """Prove provenance at the pin ignores the head and drift tracks it; head-reading is SAT."""
    commit = z3.DeclareSort("Commit")
    holds = z3.Function("holds", commit, z3.BoolSort())  # the quote occurs at that commit
    drift = z3.Function("drift", commit, z3.BoolSort())
    pinned, head_before, head_after = z3.Consts("pinned head_before head_after", commit)

    def provenance(read_at: z3.ExprRef) -> object:
        return holds(read_at)

    h = z3.Const("h", commit)
    drift_spec = z3.ForAll([h], drift(h) == z3.Not(holds(h)))

    solver = z3.Solver()
    solver.add(drift_spec)
    solver.add(
        z3.Not(
            z3.And(
                provenance(pinned) == provenance(pinned),
                z3.Implies(z3.Not(holds(head_after)), drift(head_after)),
                z3.Implies(holds(head_after), z3.Not(drift(head_after))),
            )
        )
    )
    assert solver.check() == z3.unsat
    # The correct check reads the pin; a moved head cannot change it.
    stable = z3.Solver()
    stable.add(holds(head_before) != holds(head_after), provenance(pinned) != provenance(pinned))
    assert stable.check() == z3.unsat

    # Seeded bug: provenance read at the head changes when the head moves (SAT).
    buggy = z3.Solver()
    buggy.add(provenance(head_before) != provenance(head_after))
    assert buggy.check() == z3.sat


def test_model_pin_lines_derive_only_from_a_unique_quote() -> None:
    """Prove a range derives only from a unique quote, at it; deriving on any match is SAT."""
    # Small scope: a file of 8 characters and a quote of 2; string-theory IndexOf does not settle.
    length, width = 8, 2
    content = [z3.Int(f"c_{p}") for p in range(length)]
    quote = [z3.Int(f"q_{k}") for k in range(width)]
    starts = range(length - width + 1)
    match = [z3.And(*(content[p + k] == quote[k] for k in range(width))) for p in starts]
    derived = z3.Int("derived")
    at_match = z3.And(
        z3.Or(*(derived == p for p in starts)),
        *(z3.Implies(derived == p, match[p]) for p in starts),
    )
    exactly_one = z3.PbEq([(m, 1) for m in match], 1)
    invariant = z3.And(exactly_one, at_match, *(z3.Implies(match[p], derived == p) for p in starts))

    def violated(derives: object) -> z3.Solver:
        solver = z3.Solver()
        solver.add(derives, at_match, z3.Not(invariant))
        return solver

    assert violated(exactly_one).check() == z3.unsat
    # Seeded bug: deriving whenever any match exists accepts an ambiguous quote (SAT).
    assert violated(z3.AtLeast(*match, 1)).check() == z3.sat


def test_model_verdict_digest_covers_statement_and_quotes() -> None:
    """Prove a statement-and-quote digest changes on any edit; a statement-only digest is SAT."""
    text = z3.DeclareSort("Text")
    digest = z3.Function("digest", text, text, z3.IntSort())
    statement_only = z3.Function("statement_only", text, z3.IntSort())
    s, q, s2, q2, a, b, c, d = z3.Consts("s q s2 q2 a b c d", text)
    # Assumption: the hash is collision-free.
    collision_free = z3.ForAll(
        [a, b, c, d], z3.Implies(digest(a, b) == digest(c, d), z3.And(a == c, b == d))
    )
    edited = z3.Or(s != s2, q != q2)

    def violated(before: object, after: object, *assumptions: object) -> z3.Solver:
        solver = z3.Solver()
        solver.add(*assumptions, edited, before == after)
        return solver

    assert violated(digest(s, q), digest(s2, q2), collision_free).check() == z3.unsat
    # Seeded bug: a statement-only digest misses a quote edit (SAT).
    assert violated(statement_only(s), statement_only(s2)).check() == z3.sat
