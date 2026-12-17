---
name: Feature / Package Proposal
about: Propose a new feature, module, or package in tau
labels: enhancement
---

<!-- As a **<role>**, I can **<capability>**, so that **<benefit>**. -->

## Outcome

<!-- What consumer behavior or capability should exist when this is done? -->

## Upfront Classification

- **Which repo?** This change names nothing private and nothing specific to one org; overlay-specific parts go to an overlay.
- **Visibility:** Public (`tau`) — confirmed no overlay names, internals, secrets, or work IP
- **Package kind:** `script` | `tool` | `service`
- **Runtime & rationale:** (default Python; note alternatives if deviating)
- **Reuse check:** What existing `tau` module/package can this build on?

## Design Notes

- **Ideal → Balanced trade-offs:**
- **Formal model needed?** (`Level 1` types/properties vs `Level 2` Quint/Z3 state machine)
