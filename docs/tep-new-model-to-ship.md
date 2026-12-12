---
id: tep-new-model-to-ship
kind: tep
status: draft
title: Executable Model-to-Ship Delivery
applies_to: repo
depends_on:
  - tep-0000
  - tep-0001
  - tep-0002
  - tep-0005
  - tep-0007
  - tep-0010
  - adr-0003
  - guide-model-to-ship
  - guide-pr-review
  - standard-testing-and-ci
occurrences:
  - date: 2026-12-12
    ref: https://github.com/e0da/tau/pull/380
    note: The lane spec linked a formal model of operational waits that did not cover cleanup or adapter behavior.
  - date: 2026-12-12
    ref: https://github.com/e0da/tau/issues/383
    note: Review repeatedly encountered host-identity bugs before the adapter used the canonical value its dependency exposed.
  - date: 2026-12-12
    ref: https://github.com/e0da/tau/issues/391
    note: Review of cleanup repeatedly revisited action dependencies, incomplete observations, and plan/apply races.
---

# Executable Model-to-Ship Delivery

[Tracking issue #393](https://github.com/e0da/tau/issues/393)

## Proposal

Make the existing model-to-ship spine executable. For a non-trivial change, start with the observable behavior and its source. Model the behavior mathematically before implementing it. Derive executable BDD from the model, build outside-in through red–green TDD, and give the reviewer the same evidence the builder used. A fixup returns to the first link whose claim failed.

## Evidence through delivery

| Stage | Evidence |
| :--- | :--- |
| Ground the work | Pin the source and existing behavior. Name the actor, entry point, and intended observable outcome. Link consequential decisions to their evidence. |
| Model before building | Define state, transitions, assumptions, and invariants. Use algebraic laws and properties for simple behavior and a bounded executable model for concurrency, destructive changes, and recovery. Show a reachable success case and a seeded defect the model detects. Probe dependencies where the model assumes a capability or behavior. |
| Derive BDD and slice | Translate traces into Given/When/Then scenarios with observable outcomes at the CLI, API, or UI. Link scenarios to the requirements and invariants they exercise. Slice along design dependencies so each PR has a claim a reviewer can evaluate. |
| Build outside-in | Observe the public scenario fail for the intended reason. Drive the use case inward with red–green steps. Check invariant refinement against the implementation, run shared fake and real conformance cases for ports, and verify the composed entry point. Retain evidence at the reviewed revision. |
| Review and fix | Give an independent reviewer the head, requirements, invariants, scenarios, CI status, and outstanding assumptions. Judge intent and correctness on two axes. A blocker names the failed claim and its counterexample. Fix the model, spec, code, or contract where the failure originated, then recheck affected evidence and reply in the original thread. |
| Ship and learn | Apply the repo's readiness and merge policy, confirm the landed result, and exercise deployment claims at the release boundary. Route a miss to the lowest evidence rung that could have caught it and the outermost repo that can own the corrective check. |

For example, a cleanup plan must remove a worktree before deleting its checked-out branch across the whole plan. A bounded model can enumerate dependencies that cross cleanup groups. A BDD scenario can pair a finished lane's worktree with an otherwise orphaned branch. A property test can compare the planner's order with the dependency relation. A Git conformance case can establish the real precondition. [PR #386 retrospective](https://github.com/e0da/tau/issues/391)

## Existing guidance and reconciliation

| Existing owner | What differs today | Reconciliation to evaluate |
| :--- | :--- | :--- |
| [Model-to-Ship](guides/model-to-ship.md), [AGENTS](../AGENTS.md), [ADR-0003](adrs/0003-architecture-and-governance-invariants.md) | The guide distinguishes levels of modeling. The root rule emphasizes Z3 and BDD. ADR-0003 defines testing and architecture decisions. | Put modeling thresholds and stage order in the existing guide. Keep the root rule as an entry point. Amend an ADR if a decision changes its recorded guarantees. |
| [Testing and CI](standards/testing-and-ci.md), [TEP-0001](teps/0001-assurance-by-composition.md), [TEP-0007](teps/0007-burn-downs-and-verification-structure.md) | The current standard describes domain-only mutation and a coverage floor. Draft assurance and verification-structure proposals describe different checks and placement. | Inventory what CI actually runs, identify the governing decision for each difference, and update the standard with the corresponding implementation. Verify model, refinement, BDD binding, and real conformance as distinct claims. |
| [Docs validator](../py/tau/domain/docs.py), [lane spec](specs/lane.md) | The validator checks proof and feature paths and the existence of a model dependency. A spec with an unrelated model dependency can satisfy those checks. | Extend the existing graph with claim-level links to executable evidence. Keep semantic adequacy with review. Replay both a missed and a valid link before proposing a gate. |
| [PR Review](guides/pr-review.md), [Git and GitHub](guides/git-and-github.md), [PR gates](../py/tau/app/pr/__init__.py) | [#389](https://github.com/e0da/tau/issues/389) proposes parallel review and CI feedback. [#382](https://github.com/e0da/tau/issues/382) proposes reviewer continuity. The merge wrapper executes sequential merges while stack tooling supports an atomic prefix. | Make readiness depend on current review and CI evidence. Evaluate review start timing and context continuity separately. Verify merge semantics against the active repository policy before aligning the guide and wrapper. |
| [Overlay ownership](teps/0002-overlays.md), [Miss Routing](teps/0005-miss-routing.md), [Grammar D8](teps/0010-grammar.md) | The base defines reusable checks. Overlays own contextual policy and private evidence. Harnesses consume guidance differently. | Audit the effective overlay and harness rules privately. Record each conflict with its owning rule and executable check. Publish the shared procedure through the existing harness adapters. |

## Prior art

[Pocock's two-axis review](https://github.com/mattpocock/skills/blob/26fa27ad68141638ee4bc87a99b37dbca79a13da/skills/engineering/code-review/SKILL.md) gives spec and standards their own judgment. [pstack's babysit playbook](https://github.com/cursor/plugins/blob/c6a1d764ee9eb0308ee099e17c04e566c76128b9/pstack/skills/poteto-mode/playbooks/babysit.md) verifies claims and replies after pushing the fix. [Antigravity walkthroughs](https://antigravity.google/docs/walkthrough/) show how to hand over observed behavior. [Claude Code Review](https://code.claude.com/docs/en/code-review) verifies and deduplicates findings before posting. [Codex review guidance](https://developers.openai.com/blog/custom-code-review-rules-for-codex) tests scoped rules against triggering, safe, and unrelated changes. Use these patterns with tau's evidence and ownership model.

## Code before prose

- Extend the existing document graph and docs check first. Candidate inputs are stable requirement, invariant, and scenario IDs plus executable test selectors. Start with the smallest shape that can detect a missing or unrelated declared link. File existence and semantic entailment are different claims.
- Keep model checks, scenario bindings, refinement tests, and adapter conformance with their existing runners. Reuse the PR verification surface and readiness path. A final diff can establish what evidence exists at the reviewed revision. Observe the build during the pilot to establish when modeling happened.
- Keep prose for scope, assumptions, decisions, and judgments. Once an executable check owns a rule, collapse repeated instructions to a pointer.

## How to develop the draft

1. Complete the conflict inventory. Include the effective rules in each overlay and harness, their owners, what actually runs, and the evidence supporting each proposed reconciliation.
2. Replay frozen heads from #380, #381, and #386 alongside healthy controls. Use only evidence available at each head. Exercise a linked-but-unrelated model and a correctly linked slice. Coordinate with [#388](https://github.com/e0da/tau/issues/388) and [#390](https://github.com/e0da/tau/issues/390).
3. Pilot model-first authoring on a stateful slice. Record which discoveries came from modeling, dependency probes, BDD, implementation checks, or review. Measure this separately from reviewer recall, recurring blockers, and false blockers on replay.
4. Before proposing acceptance, show a reproducible red check on main and identify the routine work it replaces. Drop a candidate check if it adds no useful detection. Follow TEP-0000 for adopting changes to policy or gates.
