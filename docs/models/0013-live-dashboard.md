---
id: model-0013-live-dashboard
kind: model
status: draft
title: Formal Model of the Live Dashboard Deck, Channels, Attention Ledger, and Stack Folding
applies_to: repo
depends_on:
  - adr-0003
  - guide-model-to-ship
evidence:
  - py/tests/test_live_dashboard_model.py
---

# Formal Model: Live Dashboard

The Stage 2 Level 2 Quint formal model for e0da/tau#543. It specifies and verifies the core invariants of the Live Dashboard deck, two-channel ordering (`my_order` vs `recommended`), atomic card resolution with an append-only attention ledger, stack-as-unit entity folding, batch deck validation, and canonical component completeness.

The model lives in `docs/models/live-dashboard/live_dashboard.qnt`, with thirteen load-bearing seeded defect modules in `docs/models/live-dashboard/live_dashboard_defects.qnt`, and is exercised by `py/tests/test_live_dashboard_model.py` (`mise run model:check`).

## State space

- **Cards (`raw_cards`):** Bounded set of cards carrying required fields (`title`, `url`), optional edges (`ticket`, `pr`, `owner`), concern tag (`review`, `build`, `ops`), priority weight, closed state, draft state, and review kind (`direct` vs `team`).
- **Deck channels (`my_order`, `recommended`, `active_channel`, `changed_cards`):** Two independent views over eligible (open, non-draft) cards. `recommended` orders by active attention-budget slot concern first, then by card weight.
- **Attention ledger (`ledger`, `budget`, `actual`, `carry_forward_deficit`):** Append-only event log recording `card_answered`, `interrupt_borrow`, `reconcile_repay`, and `reconcile_forgive` events tagged by concern.
- **Stack unit (`stack_unit`, `fold_linked_entities`, `rendered_stack_cards`):** PR base-branch chain collapsed into one stack unit (at most one merge point, optional `owner`) with configurable folding of a linked bug into a single combined card carrying the higher weight.
- **Component registry (`component_registry`):** Tracks all 8 canonical dashboard components (`dashboard_schemas`, `resolver_graph`, `deck_validator`, `generic_resolvers`, `deck_channels`, `attention_budget`, `liveview_ui`, `thin_cli`).
- **Card policy state (`settled_items`, `refused_cards`, `posted_outbound`):** Tracks pre-card overlay policy settlements (`policy.settled`), refused forbidden card kinds (`card.refused`), and outbound posts gated by explicit `draft-yes` (`y`) answers in the ledger.

## Invariants (`inv_all`)

1. **`inv_batch_validation_and_optional_edges`:** `deck_validate` reports all missing required edges (`title`, `url`) across all cards in one batch pass without short-circuiting. Missing optional edges (`ticket`, `pr`, `owner`) render cleanly as absent and never fail validation.
   - *Seeded defects:* `defect_short_circuit_validation`, `defect_optional_edge_fails_validation`.
2. **`inv_two_channel_non_destructive`:** Toggling between `my_order` and `recommended` never mutates `my_order`. Live re-weighting reorders `recommended` immediately while never reordering `my_order` (only marking `changed`). Closed and draft subjects are absent from both channels; swipe-left moves the top card back by one step in `my_order`.
   - *Seeded defects:* `defect_toggle_mutates_my_order`, `defect_reweight_reorders_my_order`.
3. **`inv_atomic_answer_and_append_only_ledger`:** The attention ledger is strictly append-only (monotonic length, prefix preserved). Answering a card atomically removes it from both channels and appends a `card_answered` event tagged by concern. Deficits (`budget - actual`) carry forward non-negatively; interrupt borrows debit a named concern; period reconcile explicitly logs `reconcile_repay` or `reconcile_forgive`.
   - *Seeded defects:* `defect_answer_without_ledger`, `defect_ledger_truncation`.
4. **`inv_stack_as_unit_and_folding`:** A PR base-branch chain collapses into one stack card with at most one merge point. Direct-user and team review requests remain distinct. When `fold_linked_entities` is enabled, a linked bug folds into one combined card carrying both links and the higher weight with no duplicate card.
   - *Seeded defects:* `defect_duplicate_folded_bug`, `defect_two_merge_points`.
5. **`inv_completeness_551`:** All 8 canonical dashboard components are tracked in `component_registry`.
   - *Seeded defect:* `defect_missing_component_551`.
6. **`inv_card_policy_rules`:** Enforces the four generic card policy rules:
   - *Evidence travels with the card:* a card whose kind declares `required_evidence` cannot validate or enter the deck while any required evidence key is missing (`defect_missing_required_evidence_in_deck`).
   - *Pre-card policy settlement:* an item settled by an overlay policy rule logs `policy.settled` to the append-only ledger and never creates a card in the deck (`defect_settled_item_creates_card`).
   - *Forbidden card kinds:* any kind declared in overlay `forbidden_kinds` never enters the deck and is refused and logged as `card.refused` (`defect_forbidden_kind_in_deck`).
   - *Outbound posts are `draft-yes` cards:* no outbound item is ever posted without a `draft-yes` card having an explicit recorded `y` answer in the ledger (`defect_outbound_post_without_draft_yes`).

## Verification

- **Bounded symbolic proof (Apalache):** `quint verify --max-steps=5 --invariant=inv_all docs/models/live-dashboard/live_dashboard.qnt` proves `inv_all` with `The outcome is: NoError`.
- **Simulation:** `quint run --max-samples=2000 --max-steps=20 --invariant=inv_all docs/models/live-dashboard/live_dashboard.qnt` reports `[ok] No violation found`.
- **Seeded defects:** All 13 defect modules in `docs/models/live-dashboard/live_dashboard_defects.qnt` produce concrete `[violation]` counterexamples against their target invariants.
