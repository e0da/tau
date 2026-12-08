---
id: model-0005-causal-graph
kind: model
status: active
title: Formal Model of the Causal Graph, Breakage Propagation, and Pinned Provenance
applies_to: repo
depends_on:
  - adr-0003
  - workflow-model-to-ship
evidence:
  - py/tests/test_causal_graph_model.py
---

# Formal Model: Causal Graph & Pinned Provenance

Verified by executable Z3 proofs (`UNSAT` invariants + seeded-bug `SAT` counterexamples) in `py/tests/test_causal_graph_model.py` (`mise run model:check`).

## State Space

- **Nodes:** sources (frozen, hashed), pins (repo, commit, path, line range, quote), requirements, decisions, observations, questions, models, specs, evidence, stories, misses, and governed docs.
- **Edges:** `rests_on` (a node depends on an upstream node), `covers`, `supersedes`, `evidence`.
- **Local breakage** of a node: its pinned quote is absent at its commit, its source hash changed, its verdict digest no longer matches, it is superseded, or its evidence path is missing.
- **Flagged:** a node reported unhealthy.

## Invariants

1. **Breakage Propagation:** A node is flagged if and only if it is broken or rests, at any depth, on a broken node. No downstream node of a broken one is reported healthy, and no node is flagged without a broken ancestor or itself. (Seeded bug: one-hop propagation misses a node two edges down.)
2. **Acyclic Dependence:** A strict rank on every `rests_on` edge admits no cycle of any length. (Seeded bug: a non-strict rank admits a cycle.)
3. **Stable Provenance, Separate Drift:** A pin's provenance check reads only its pinned commit, so later commits never break it; drift is reported exactly when the quote no longer holds at the head. (Seeded bug: checking provenance at the head breaks pins when unrelated code moves.)
4. **Unique Anchor:** A pin's line range is derived from its quote only when the quote occurs exactly once at the pinned commit, and the derived range is that occurrence. (Seeded bug: deriving from any match when the quote occurs twice is ambiguous.)
5. **Verdict Pinning:** A verdict's digest covers both the statement and its quotes, so editing either invalidates the verdict. (Seeded bug: a statement-only digest keeps a verdict valid after a quote edit.)

## Scope

Invariants 1 and 2 are checked over every graph of 6 nodes (invariant 1 over every DAG in topological numbering, invariant 2 over cycles of any length); invariant 4 over files of 8 characters and quotes of 2 (small-scope hypothesis). Invariant 5 assumes a collision-free hash. The platform implementation will be checked against these invariants with Hypothesis property tests over larger graphs when it lands.
