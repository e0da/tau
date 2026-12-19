---
id: spec-live-dashboard
kind: spec
status: active
title: Live Dashboard and Attention Deck Specification
applies_to: ex
depends_on:
  - tep-2
  - tep-4
  - model-0013-live-dashboard
evidence:
  - docs/specs/live-dashboard.feature
---

# Spec: Live Dashboard and Attention Deck

The Live Dashboard and Attention Deck (`e0da/tau#543`) is a live, keyboard- and swipe-driven attention queue backed by a lazy typed entity graph, two non-destructive deck channels (`my_order` and `recommended`), an append-only JSONL attention ledger, stack-as-unit PR grouping, and overlay-extensible card policy rules.

All formal invariants are proved in [model-0013-live-dashboard](../models/0013-live-dashboard.md) (`docs/models/live-dashboard/live_dashboard.qnt`) and verified against 13 load-bearing seeded defects.

## Precedent

Every subsystem in this specification builds directly on existing `tau` artifacts:

| Capability | Existing Repo Artifact | How Live Dashboard Reuses / Extends It |
| --- | --- | --- |
| Typed data pipeline & ports | `ex/lib/tau/app/data_access/pipeline.ex`, `ex/lib/tau/contracts/data_access.ex`, `ex/lib/tau/domain/stepper.ex` | Pure domain steppers and port-backed pipelines for lazy resolver graph traversal, batch validation, and channel projection |
| Web server, OTP supervision & hexagonal boundaries | `ex/lib/tau/entrypoints/journal/` (Plug/Bandit + OTP supervision + `:boundary`) | Phoenix LiveView / Bandit entrypoint supervised under `Tau.Entrypoints.DashboardWeb.*` with `:boundary` enforcing hexagonal isolation |
| Schemas & walking skeleton CLI | `schemas/architecture.cue`, `schemas/maturity.cue`, `schemas/vocabulary.cue`, `schemas/deck.cue` | CUE contracts for card kinds, views, policy rules, and deck payloads; thin `tau deck` / `tau dashboard` CLI |
| Formal model & invariants | `docs/models/0013-live-dashboard.md`, `docs/models/live-dashboard/live_dashboard.qnt` | Level 2 Quint model proving batch validation, two-channel non-destructiveness, atomic ledger append, stack folding, completeness, and all 4 card policy rules |
| Append-only JSONL ledger events | Dotted JSONL event convention (`budget.set`, `slot.start`, `slot.end`, `card.sent`, `card.answered`, `policy.settled`, `card.refused`, `reconcile.proposed`, `reconcile.applied`) | Strictly append-only, concern-tagged event log driving attention budgets, deficits, interrupt borrows, reconciliation, and policy audit trails |

## Architectural Decisions (ADR)

### ADR-D1: Elixir/OTP + Phoenix LiveView Server, Thin Python CLI

Per ADR-0002, all data modeling, typed entity-graph resolution, lazy caching, batch `deck validate`, attention-budget slot rotation, card policy evaluation, and Phoenix LiveView rendering live in `ex/`. Python keeps only the thin `tau deck` / `tau dashboard` CLI entrypoint that talks to the Elixir server or invokes its CUE-validated contracts.

### ADR-D2: Cross-Entity Deduplication `[Inference]`

> [!NOTE]
> **`[Inference]`** — Coordinator call, not maintainer verbatim wording. Recorded explicitly so the maintainer can overturn or refine it cleanly before Stage 4.

When an open bug ticket links to an open PR stack that also qualifies for the deck, the dashboard folds them into **one linked card** carrying both links and the higher priority weight (`max(stack.weight, bug.weight)`), eliminating duplicate cards. Folding is configurable per view with `fold_linked_entities: true` as the default; setting `fold_linked_entities: false` renders the stack and the linked bug as two separate cards.

### ADR-D3: Overlay Data Boundary

Per TEP-2 (`docs/teps/2-overlays.md`), `tau` is the public base and names no overlay. All overlay-specific configuration and plugins—card kinds, eligibility predicates, concern weights and attention budgets, `forbidden_kinds`, `policy_rules`, `required_evidence`, view definitions, and external tracker resolvers—are supplied by overlays as data or pluggable adapters.

### ADR-D4: Atomic Answer + Append-Only Ledger

Every answered card atomically appends a concern-tagged `card.answered` event to the append-only JSONL ledger **before** marking the card answered and removing it from both `my_order` and `recommended`. Ledger history is strictly append-only (monotonic length, prefix preserved); no operation truncates or mutates prior events.

## Core Semantics

### 1. Lazy Graph Resolution & Batch Validation

- Entity edges (`ticket`, `pr`, `owner`, etc.) resolve lazily on demand with per-edge caching.
- `deck validate` runs in a single batch pass across all cards and reports **every** missing required field (`title`, `url`, and any `required_evidence` keys declared by the card's kind) without short-circuiting on the first failure.
- Missing optional edges (`ticket`, `pr`, `owner`) render cleanly as absent and never fail validation.

### 2. Catch-Up Swipe & Non-Destructive Two-Channel Sorting

- The deck maintains two independent views over eligible (open, non-draft, policy-admitted) cards:
  - `my_order`: user-curated catch-up queue. Swipe-left moves the top card back by one step.
  - `recommended`: system-computed queue ordered by active attention-budget slot concern first, then by card weight descending.
- Toggling between `my_order` and `recommended` is strictly non-destructive and never mutates `my_order`.
- Live re-weighting immediately reorders `recommended` while never reordering `my_order`; it only marks affected cards as `changed`.
- When a subject closes externally, it leaves both channels cleanly.

### 3. Attention Budget & Append-Only JSONL Ledger

- Concerns (e.g., `review`, `build`, `ops`) carry configured attention budgets and rotate through active slots (`budget.set`, `slot.start`, `slot.end`).
- Answering a card logs `card.answered` tagged with the card's concern and increments actuals for that concern.
- Deficits (`budget - actual`, floored at `0`) carry forward non-negatively.
- Interrupt borrows debit a named concern and log the borrow event.
- Period reconciliation proposes (`reconcile.proposed`) and applies (`reconcile.applied`) explicit repay or forgive decisions without silently erasing deficits.

### 4. Stack-as-Unit & Review Semantics

- A PR base-branch chain collapses into one stack card; a lone PR is a stack of length 1.
- Every stack has at most one merge point.
- Direct-user review requests and team review requests remain distinct (`direct` vs `team`).
- Owner is optional and renders cleanly when absent.
- Cross-entity folding follows ADR-D2 (`fold_linked_entities: true` default).

### 5. Generic Card Policy Rules

All four policy rules are enforced by the domain and proved in `inv_card_policy_rules`:

1. **Evidence travels with the card:** A card whose kind declares `required_evidence` cannot pass `deck validate` or enter either deck channel while any required evidence key is missing.
2. **Pre-card policy settlement:** If an overlay policy rule settles an item prior to card creation, it logs `policy.settled` to the append-only ledger and **never** creates a card in the deck.
3. **Forbidden card kinds:** Any card whose kind is declared in overlay `forbidden_kinds` **never** enters the deck; it is refused and logged as `card.refused`.
4. **Outbound posts are `draft-yes` cards:** No outbound item is ever posted without a `draft-yes` card having an explicit recorded `y` answer (`card.answered` with `answer: "y"`) in the append-only ledger.

## Hexagonal Module Layout

All 8 canonical components (`dashboard_schemas`, `resolver_graph`, `deck_validator`, `generic_resolvers`, `deck_channels`, `attention_budget`, `liveview_ui`, `thin_cli`) map cleanly onto `tau`'s hexagonal architecture (`:boundary`-enforced):

| Layer | Namespace | Canonical Components | Responsibilities |
| --- | --- | --- | --- |
| Contracts | `Tau.Contracts.Dashboard.*` | `dashboard_schemas` | Typed structs, behaviours/ports for resolvers, policy evaluators, and ledger sinks; CUE schema alignment (`schemas/deck.cue`) |
| Domain | `Tau.Domain.Dashboard.*` | `deck_validator`, `deck_channels`, `attention_budget` | Pure batch validation, two-channel projection, swipe/reweight transitions, stack-as-unit folding, budget/deficit math, and the 4 card policy rules (zero IO) |
| App | `Tau.App.Dashboard.*` | `resolver_graph` | Lazy entity-graph orchestration, cache coordination, atomic answer-and-log use cases, period reconcile workflows |
| Adapters | `Tau.Adapters.Dashboard.*` | `generic_resolvers` | Pluggable Git/PR/tracker resolvers, append-only JSONL ledger file adapter, overlay config loader |
| Entrypoints (Web) | `Tau.Entrypoints.DashboardWeb.*` | `liveview_ui` | Phoenix LiveView / Bandit server, keyboard/swipe handlers, ARIA-first templates, OTP supervision |
| Entrypoints (CLI) | `py/tau/entrypoints/` (`tau deck` / `tau dashboard`) | `thin_cli` | Thin Python CLI delegating to the Elixir server and CUE contracts |

## ARIA-First Accessibility Contract

The Phoenix LiveView UI (`Tau.Entrypoints.DashboardWeb.*`) satisfies an ARIA-first accessibility contract:

- **Labelled regions:** Distinct landmark regions with `aria-label` for the active deck channel, attention-budget bar, and card detail panel.
- **Announced stack position:** Live region (`aria-live="polite"`) announces current card position (e.g., `Card 1 of N`), channel switches, and stack size.
- **Keyboard and button swipe equivalents:** Every swipe gesture (swipe-left defer, swipe-right answer, channel toggle, expand/collapse) has a first-class keyboard shortcut and an accessible button with explicit `aria-label`.
- **Fold discipline:** At most 3 rows are shown above the fold per card, with an explicit keyboard- and screen-reader-accessible expand control for full evidence and linked entities.

## Maturity Manifest Plan (`#551`)

At implementation time (Stage 4), `docs/maturity/live-dashboard.cue` will register all 8 canonical components (`dashboard_schemas`, `resolver_graph`, `deck_validator`, `generic_resolvers`, `deck_channels`, `attention_budget`, `liveview_ui`, `thin_cli`) against `schemas/maturity.cue`, tracking each component's verification evidence from model proof through BDD scenarios and LiveView integration tests.

## Executable BDD Specification

Executable Gherkin scenarios live in [live-dashboard.feature](live-dashboard.feature).
