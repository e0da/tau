---
id: model-0001-software-channels
kind: model
status: active
title: Formal Model of Software Channel Inheritance and Context Precedence
applies_to: repo
depends_on:
  - adr-0003
  - workflow-model-to-ship
evidence:
  - py/packages/tau-gov/tests/test_channel_model.py
---

# Model 0001: Software Channel Inheritance & Context Precedence

Before implementing `tau-core`'s Software Channels primitive (Phase 5), we prove three invariants with the Z3 SMT solver (`mise run model:check`).

## Domain

- A finite set of boolean feature flags $F$.
- Channels $C = \{\text{stable}, \text{beta}, \text{alpha}\}$ with inheritance edges $\text{alpha} \to \text{beta} \to \text{stable}$.
- Each channel provides an optional override per flag; `stable` provides a **total** base definition for every $f \in F$.
- Any execution **Context** may supply an optional per-scope boolean override for any $f \in F$.

## Proven Invariants

1. **Totality:** For every channel $c \in C$ and flag $f \in F$, resolution always yields a defined boolean (`true` or `false`)—never undefined.
2. **Strict Precedence:** Resolution obeys `Context override > Channel override > Parent channel > Stable base` for all possible boolean assignments (proven `UNSAT` to violate).
3. **Acyclicity & Counterexample Detection:** A valid inheritance DAG (`alpha → beta → stable`) admits a strict topological rank ordering (`SAT`), while any cyclic inheritance graph is proven `UNSAT` (no topological ordering exists); seeded precedence bugs are caught as `SAT` counterexamples.
