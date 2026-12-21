---
id: model-0001-software-channels
kind: model
status: active
title: Formal Model of Software Channel Inheritance and Context Precedence
applies_to: repo
depends_on:
  - adr-0003
  - guide-model-to-ship
evidence:
  - py/tests/test_channel_model.py
---

# Model 0001: Software Channel Inheritance & Context Precedence

Executable Quint evidence lives in `models/software_channels/software_channels.qnt` and runs through `mise run model:check`.

## Domain

- A finite set of boolean feature flags $F$.
- Channels $C = \{\text{stable}, \text{beta}, \text{alpha}\}$ with inheritance edges $\text{alpha} \to \text{beta} \to \text{stable}$.
- Each channel provides an optional override per flag; `stable` provides a **total** base definition for every $f \in F$.
- Any execution **Context** may supply an optional per-scope boolean override for any $f \in F$.

## Proven Invariants

1. **Totality:** For every channel $c \in C$ and flag $f \in F$, resolution always yields a defined boolean (`true` or `false`)—never undefined.
2. **Strict Precedence:** Resolution obeys `Context override > Channel override > Parent channel > Stable base` for every combination of available overrides.
3. **Acyclicity & Counterexample Detection:** No channel can transitively reach itself. A seeded Stable-to-Alpha edge closes a cycle, and a seeded resolver that prioritizes Alpha over Context violates precedence when both supply overrides.
