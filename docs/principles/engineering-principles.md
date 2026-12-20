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

> Terms updated by TEP-3 (#209): computational impedance matching → risk-proportionate effort.

Every non-trivial decision in `tau` cites which principles shaped it and what choice changed.

## Design & Reduction (`pstack` + Deep Modules)

- **Holistic Target Design, Small Stacked Diffs:** Design for the best architecture, performance, and experience upfront and burn down all callers and stragglers to zero; keep individual PR diffs small and independently verifiable through PR stacking (never by downscoping the target design or shipping shortcuts).
- **Never Not Building the Machine:** Every feature exercises and strengthens the shared control plane; prefer making failure modes impossible by externality (checks, types, schemas, models) over prose reminders.
- **Decentered Multi-Modality Compute:** Route each step to the right compute modality (deterministic checks, formal verifiers, calibrated local System One classifiers such as OneJev, classical software, and generative agents) rather than brute-forcing everything with an LLM.
- **Maintainable Human Governance:** Keep the maintainer deciding architecture, intent, and trade-offs on derived evidence rather than passively monitoring raw diffs.
- **Nothing Is Sacred:** Early assumptions and names are hypotheses; evolve and rename holistically with zero stragglers.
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
- **Separate diff size from design scope:** Keep each stacked PR small and reviewable without shrinking the holistic target architecture or leaving stragglers behind.
