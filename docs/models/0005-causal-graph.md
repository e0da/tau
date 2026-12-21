---
id: model-0005-causal-graph
kind: model
status: active
title: Formal Model of the Causal Graph, Breakage Propagation, and Pinned Provenance
applies_to: repo
depends_on:
  - adr-0003
  - guide-model-to-ship
evidence:
  - py/tests/test_causal_graph_model.py
---

# Formal Model: Causal Graph & Pinned Provenance

Executable Quint evidence lives in `models/causal_graph/causal_graph.qnt` and runs through `mise run model:check`.

## State Space

- **Nodes:** sources (frozen, hashed), pins (repo, commit, path, line range, quote), requirements, decisions, observations, questions, models, specs, evidence, stories, misses, and governed docs.
- **Edges:** `rests_on` (a node depends on an upstream node), `covers`, `supersedes`, `evidence`.
- **Local breakage** of a node: its pinned quote is absent at its commit, its source hash changed, its verdict digest no longer matches, it is superseded, or its evidence path is missing.
- **Flagged:** a node reported unhealthy.

## Invariants

1. **Breakage Propagation:** A node is flagged if and only if it is broken or rests, at any depth, on a broken node. No downstream node of a broken one is reported healthy, and no node is flagged without a broken ancestor or itself. (Seeded bug: one-hop propagation misses a node two edges down.)
2. **Acyclic Dependence:** A strict rank on every `rests_on` edge admits no cycle of any length. (Seeded bug: a non-strict rank admits a cycle.)
3. **Unique Anchor:** When a pin's line range is derived, every occurrence of its quote is at the derived position, so derivation is refused unless the quote occurs exactly once. (Seeded bug: deriving whenever any match exists anchors on one of two matches.)
4. **Verdict Pinning:** Under a collision-free hash, a verdict's digest over statement and quotes changes on a quote-only edit. (Seeded bug: an injective statement-only digest misses it.)

## Design Rules (structural, not modelled)

- **Stable provenance, separate drift:** the provenance check takes the pin's commit and never the head, so later commits cannot break it; drift is a separate report that reads the head. This holds by the implementation's signature, not as a theorem; Hypothesis property tests check it when the platform lands.

## Scope

The Quint model uses six nodes ordered by rank and seven candidate quote positions. It takes matching positions as input and checks the decision to derive an anchor. The verdict model checks which inputs are bound under the collision-free assumption. The Rust evaluator samples transitions within this scope.
