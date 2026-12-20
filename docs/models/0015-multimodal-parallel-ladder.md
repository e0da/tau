---
id: model-0015-multimodal-parallel-ladder
kind: model
status: active
title: Formal Model of Multimodal Parallel Classifier Ladder and Stage-Substance Gate
applies_to: repo
depends_on:
  - guide-model-to-ship
  - model-0014-classifier-ladder
evidence:
  - models/multimodal_parallel_ladder/multimodal_parallel_ladder.qnt
  - models/multimodal_parallel_ladder/multimodal_parallel_ladder_defects.qnt
  - py/tests/test_multimodal_parallel_ladder_model.py
---

# Formal Model of Multimodal Parallel Classifier Ladder and Stage-Substance Gate

Level 2 Quint model for `e0da/tau#583` (native `/v1/systemone` OneJev adapter, multi-question shared-state bundles, bounded parallel per-file PR classification, advisory multimodal vision rung), `e0da/tau#584` (mechanical Stage 1/Stage 3 substance gate), and `e0da/tau#596` (TypeSafe center-MAD `score_confidence`, `cache_scope`-isolated classification telemetry, and same-scope GitHub outcome join & idempotent `promote_cases`).

- **Model:** [multimodal_parallel_ladder.qnt](../../models/multimodal_parallel_ladder/multimodal_parallel_ladder.qnt)
- **Seeded defects:** [multimodal_parallel_ladder_defects.qnt](../../models/multimodal_parallel_ladder/multimodal_parallel_ladder_defects.qnt)

## Scope & State Space

- **SystemOne primitive decisions (`decisions`):** Models native `noul`, `choice`, and `score` outputs with `prob_a`, `prob_b`, `prob_c`, `max_prob`, `min_confidence`, `abstained`, and `predicted`.
- **Shared-state multi-question bundles (`bundles`):** Models a `/v1/systemone` bundle evaluating `requested_qids` over `shared_state_id` and emitting `emitted_qids` in exact declared order.
- **Bounded parallel batches & human-review routing (`batches`, `in_flight`, `max_concurrency`):** Tracks concurrent workers (`in_flight <= max_concurrency`), deterministic per-file output ordering (`emitted_file_ids == input_file_ids`), and routing of abstained, low-confidence, or high-risk files to human review.
- **Model-identity fail-closed checks (`identity_checks`):** Models `GET /v1/models` verification against a pinned `expected_model`, distinguishing `passed`, `unavailable`, and `wrong_model`.
- **Advisory vision rung (`vision_evals`):** Models `screenshot_caption` gating behind `calibrated`, `precision >= 95`, and `recall >= 95`.
- **Stage-substance gate (`stage_evals`):** Models `#584` stage verification over `req_count`, `unsourced_count`, `unmapped_count`, `real_system_count`, `has_precedent`, and `passed`.
- **Score center-MAD soundness (`score_evals`):** Models 4-level `score` probability distributions, center-MAD normalized confidence (`center = (k - 1) / 2`), mirror-image symmetry, and `expected_scaled` (`0..300`) distinct from confidence (`0..100`).
- **Telemetry scope isolation (`telemetry_records`):** Models recording every classification into its exact `cache_scope` (`public | private_ring | principal`) so private-ring and principal records never land in the `public` store.
- **Outcome join & idempotent promotion (`outcome_joins`, `promoted_cases`, `promoted_entry_count`):** Models automatic GitHub outcome joins restricted to matching `(pr_head, file_id, task_id)` within the same `cache_scope`, and idempotent `promote_cases` with provenance and zero duplicate IDs.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `eval_noul` | Evaluates a `noul` question (`prob_a` in `0..100`), computing `max_prob`, abstention, and predicted label. |
| `eval_choice_or_score` | Evaluates a `choice` or `score` question whose probability vector sums to `100`, enforcing abstention bounds. |
| `eval_bundle` | Evaluates a multi-question `/v1/systemone` bundle over a shared state, emitting results in exact declared question order. |
| `start_batch_worker` | Increments `in_flight` only when `in_flight < max_concurrency`. |
| `finish_batch_worker` | Decrements `in_flight` when `in_flight > 0`. |
| `complete_parallel_batch` | Records a bounded parallel per-file batch preserving input file order and routing abstained, low-confidence, or high-risk files to human review. |
| `check_model_identity` | Probes `GET /v1/models` against `expected_model`, emitting `unavailable` when unreachable, `wrong_model` on mismatch, and `passed` only on exact match. |
| `eval_vision_rung` | Evaluates `screenshot_caption`, blocking only when calibrated with `precision >= 95`, `recall >= 95`, and flagged. |
| `eval_stage_substance` | Evaluates `#584` stage substance, passing iff `req_count > 0`, `unsourced_count == 0`, `unmapped_count == 0`, `real_system_count >= 1`, and `has_precedent`. |
| `eval_score_center_mad` | Evaluates a 4-level `score` distribution, computing center-MAD confidence (`0..100`), mirror confidence, and `expected_scaled` (`0..300`). |
| `record_telemetry` | Records a classification telemetry entry in its exact `cache_scope` (`public | private_ring | principal`). |
| `join_outcome` | Joins an automatic GitHub outcome to a matching telemetry record on `(pr_head, file_id, task_id)` within the same `cache_scope`. |
| `promote_case` | Idempotently promotes a confirmed outcome-joined record (`outcome_joins.size() > 0`, `src_id` from `outcome_joins`) with provenance into `promoted_cases` without incrementing `promoted_entry_count` for duplicate IDs. |

## Invariants

1. `inv_systemone_primitive_soundness` — `noul` probability is in `0..100`, `choice`/`score` probability vectors are non-negative and sum to `100`, and abstention and confidence bounds hold per primitive.
2. `inv_bundle_order_and_completeness` — Every multi-question `/v1/systemone` bundle evaluates all requested questions over the shared state and emits results in exact declared question order.
3. `inv_parallel_batch_and_routing` — `in_flight <= max_concurrency`, emitted per-file batch results match exact input file order regardless of completion order, and low-confidence, abstained, or high-risk files are always routed to human review.
4. `inv_model_identity_fail_closed` — When `expected_model` is pinned, unreachable `GET /v1/models` yields `unavailable`, a mismatched served model yields `wrong_model`, and neither ever yields `passed`.
5. `inv_advisory_vision_rung` — `screenshot_caption` stays strictly non-blocking unless calibrated with BOTH measured `precision >= 95` and `recall >= 95`.
6. `inv_stage_substance_gate` — Stage check passes iff `req_count > 0`, zero unsourced requirements, 100% requirement-to-scenario mapping, `>= 1` real-system scenario, and populated `## Precedent`.
7. `inv_score_center_mad_soundness` — `score` confidence normalizes MAD against `center = (k - 1) / 2` (symmetric across mirror-image distributions around center, in `0..100`), distinct from `expected_level` (`0..k-1`).
8. `inv_telemetry_scope_isolation` — Every classification is recorded in its exact `cache_scope` (`public | private_ring | principal`); private-ring and principal records never land in the `public` store.
9. `inv_outcome_join_and_promotion` — Automatic GitHub outcomes join only matching `(pr_head, file_id, task_id)` within the same `cache_scope`, and `promote_cases` is idempotent with provenance, unique `case_id`s (`promoted_cases.map(c => c.case_id).size() == promoted_cases.size()`), and every `source_record_id` backed by `outcome_joins`.

## Verification & Seeded-Defect Counterexamples

### Bounded Model-Checking Proof (Apalache)

```bash
quint verify --max-steps=5 --invariant=inv_all \
  models/multimodal_parallel_ladder/multimodal_parallel_ladder.qnt
```

- **Checker:** Apalache `0.62.4` (`build: 7954daf`), `VCGen produced 46 verification condition(s)`.
- **Depth:** `--max-steps=5`.
- **Result:** `The outcome is: NoError` — `[ok] No violation found (8525ms)`.

### Simulation & Seeded-Defect Counterexamples

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  models/multimodal_parallel_ladder/multimodal_parallel_ladder.qnt
```

Result: `[ok] No violation found (78ms at 25641 traces/second)` across 2,000 traces (max 20 steps).

Every invariant is proven load-bearing via concrete counterexamples in `multimodal_parallel_ladder_defects.qnt` (all 11 seeded defects verified by `py/tests/test_multimodal_parallel_ladder_model.py`):

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_choice_sum_mismatch` | `inv_systemone_primitive_soundness` | `[violation] Found an issue` |
| `step_defect_bundle_reordered` | `inv_bundle_order_and_completeness` | `[violation] Found an issue` |
| `step_defect_concurrency_overflow` | `inv_parallel_batch_and_routing` | `[violation] Found an issue` |
| `step_defect_high_risk_unrouted` | `inv_parallel_batch_and_routing` | `[violation] Found an issue` |
| `step_defect_wrong_model_passes` | `inv_model_identity_fail_closed` | `[violation] Found an issue` |
| `step_defect_vision_blocks_below_bar` | `inv_advisory_vision_rung` | `[violation] Found an issue` |
| `step_defect_stage_passes_without_real_scenario` | `inv_stage_substance_gate` | `[violation] Found an issue` |
| `step_defect_score_mode_centered_mad` | `inv_score_center_mad_soundness` | `[violation] Found an issue` |
| `step_defect_telemetry_private_in_public` | `inv_telemetry_scope_isolation` | `[violation] Found an issue` |
| `step_defect_outcome_cross_scope_join` | `inv_outcome_join_and_promotion` | `[violation] Found an issue` |
| `step_defect_promote_duplicate_case` | `inv_outcome_join_and_promotion` | `[violation] Found an issue` |
