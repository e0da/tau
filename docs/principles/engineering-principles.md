---
id: principle-engineering
kind: principle
status: active
title: Engineering Principles and Risk-Proportionate Effort
applies_to: repo
depends_on:
  - adr-0001
  - adr-0003
---

# Engineering Principles

> Terms updated by TEP-0003 (#209): computational impedance matching → risk-proportionate effort.

Every non-trivial decision in `tau` cites which principles shaped it and what choice changed.

## Design & Reduction (`pstack` + Deep Modules)

- **Laziness Protocol:** Execute the smallest effective change that solves the problem completely. Avoid speculative abstractions.
- **Foundational Thinking:** Settle core data shapes, schemas, and boundaries before writing logic.
- **Deep Modules (Ousterhout / Pocock):** Hide substantial complexity behind narrow, clean public interfaces so readers and agents hold minimal working memory at each depth.
- **Redesign from First Principles:** Integrate new requirements as if native from day one rather than bolting on compatibility patches.
- **Attack the Premise:** When fixes fail repeatedly, write down and test the shared assumptions before trying another patch.
- **Subtract Before You Add:** Delete dead weight, unused flags, and obsolete adapters before building on top.
- **Minimize Reader Load:** Collapse unnecessary indirection, thin wrapper layers, and hidden state.
- **Semantic DRY (Single Source of Truth):** Deduplicate to clarify a shared semantic relationship and dependency direction, not to delete text that merely looks alike. Give every shared decision one declarative owner; keep coincidental similarities separate to avoid false coupling.
- **Experience First:** Prefer consumer ergonomics over implementer convenience.

## Execution & Verification

- **Prove It Works:** A passing build or typecheck is not proof. Run the real flow and attach observable evidence.
- **Fix Root Causes:** Resolve underlying defects rather than patching symptoms.
- **Sequence Work into Verifiable Units:** Slice multi-part work into small, linear, independently testable stacked branches.
- **Test Behavior, Not Implementation:** Assert observable contracts at deep module seams, not private helper wiring.
- **Explain the Number:** Ground every metric or benchmark in how it was measured.

## Risk-Proportionate Effort (Agentic Execution)

Treat **reasoning effort**, **execution scope**, and **verification depth** as independent controls:

- **Allocate effort at decision boundaries:** Spend high reasoning on architecture, modeling, conflicting requirements, and unexpected test failures; spend minimal effort on mechanical edits, prescribed tool calls, and formatting.
- **Interaction over introspection:** If running a fast test or tool takes two seconds, run it for external evidence instead of speculating.
- **State over history:** Carry established state (specs, ADRs, failing tests) between stages rather than noisy dead-end transcripts.
- **Separate scope from reasoning:** Thinking deeply about a narrow bug never grants permission to widen scope.
