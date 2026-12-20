---
id: model-0019-rework-outcome-harvesting
kind: model
status: active
title: Formal Model of GitHub Rework Outcome Harvesting
applies_to: repo
depends_on:
  - guide-model-to-ship
  - model-0014-classifier-ladder
evidence:
  - models/rework_outcome_harvesting/rework_outcome_harvesting.qnt
  - models/rework_outcome_harvesting/rework_outcome_harvesting_defects.qnt
  - py/tests/test_rework_outcome_harvesting_model.py
---

# Formal Model of GitHub Rework Outcome Harvesting

Level 2 Quint model for `e0da/tau#601` (Stage 2: temporal, provenance, and RA-SZZ invariants of GitHub rework outcome harvesting before merging any rework-harvester implementation).

- **Model:** [rework_outcome_harvesting.qnt](../../models/rework_outcome_harvesting/rework_outcome_harvesting.qnt)
- **Seeded defects:** [rework_outcome_harvesting_defects.qnt](../../models/rework_outcome_harvesting/rework_outcome_harvesting_defects.qnt)

## Scope & State Space

- **Harvested outcomes (`outcomes`):** Models commits and PRs (`reviewed_sha`, `fix_sha`, `merge_sha`, timestamps), reviews (`REQUEST_CHANGES` vs `APPROVED`), post-merge follow-up PRs (`substantive` vs `cosmetic` per RA-SZZ), reverts, `miss`-labelled issues (`linked_miss_issue`), and the right-censoring maturity window (`MATURITY_DAYS = 14`).
- **Multi-signal resolution (`resolutions`):** Models deterministic precedence when multiple valid signals hit the same `(sha, path)` target across the four provenance tiers: `linked_miss_issue` (rank 4) > `post_review_blocker_fix` (rank 3) > `post_merge_fix_or_revert` (rank 2) > `clean_matured` (rank 1).

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `harvest_post_review_blocker` | Emits a `high` outcome with provenance `post_review_blocker_fix` bound strictly to `reviewed_sha` (never `fix_sha` or `merge_sha`) when review state is `REQUEST_CHANGES` and `event_ts > reviewed_ts`. |
| `harvest_post_merge_followup` | Emits a `high` outcome with provenance `post_merge_fix_or_revert` only when RA-SZZ `churn_kind == substantive`, `followup_ts > merge_ts`, and the file is not a co-changed test file in a mixed prod+test fix PR; `cosmetic` follow-ups and co-changed test files are omitted. |
| `harvest_revert_or_miss_issue` | Emits a `high` outcome (`linked_miss_issue` or `post_merge_fix_or_revert`) only when `event_ts > merge_ts` and (for `post_merge_fix_or_revert`) not a co-changed test file in a mixed prod+test PR. |
| `harvest_clean_merge` | Emits a confirmed clean `low` negative (`clean_matured`) only when `now_ts - merge_ts >= 14`; unmatured merges are omitted. |
| `resolve_target_signals` | Resolves any non-empty subset of valid provenance signals on `(sha, path)` so positive rework dominates `clean_matured` and the highest-confidence tier wins deterministically. |

## Invariants

1. `inv_prefix_sha_binding` — Every emitted `post_review_blocker_fix` outcome binds to `reviewed_sha`, never to `fix_sha` or `merge_sha`.
2. `inv_cosmetic_churn_excluded` — Cosmetic/lint/formatting/docs-only follow-ups (`churn_kind == cosmetic`) never produce an emitted `high` defect outcome.
3. `inv_right_censoring` — A clean merge with `age < 14` days (`now_ts - target_ts < MATURITY_DAYS`) is never emitted as a confirmed clean `low` negative.
4. `inv_causal_time_order` — Every emitted `high` rework outcome satisfies `event_ts > target_ts`; an event at or before the target commit/merge timestamp never labels that target.
5. `inv_precedence_deterministic` — When multiple valid signals hit the same `(sha, path)`, positive rework strictly dominates any clean `low` negative and the highest-confidence provenance tier (`linked_miss_issue` > `post_review_blocker_fix` > `post_merge_fix_or_revert` > `clean_matured`) wins deterministically.
6. `inv_no_cochanged_test_blame` — When a `fix:` / revert PR touches at least one non-test (production) file alongside test files, co-changed test files are never blamed as `post_merge_fix_or_revert`; test-only fix PRs still blame their test files.

## Verification & Seeded-Defect Counterexamples

### Bounded Model-Checking Proof (Apalache)

```bash
quint verify --max-steps=5 --invariant=inv_all \
  models/rework_outcome_harvesting/rework_outcome_harvesting.qnt
```

- **Checker:** Apalache `0.62.4` (`build: 7954daf`), `VCGen produced 5 verification condition(s)`.
- **Depth:** `--max-steps=5`.
- **Result:** `The outcome is: NoError` — `[ok] No violation found (5228ms)`.

### Simulation & Seeded-Defect Counterexamples

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  models/rework_outcome_harvesting/rework_outcome_harvesting.qnt
```

Result: `[ok] No violation found (53ms at 37736 traces/second)` across 2,000 traces (max 20 steps).

Every invariant is proven load-bearing via 1-to-1 concrete counterexamples in `rework_outcome_harvesting_defects.qnt` (verified with both Apalache `quint verify` and `quint run`):

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_wrong_sha_binding` | `inv_prefix_sha_binding` | `[violation] Found an issue` |
| `step_defect_cosmetic_churn_high` | `inv_cosmetic_churn_excluded` | `[violation] Found an issue` |
| `step_defect_premature_clean_negative` | `inv_right_censoring` | `[violation] Found an issue` |
| `step_defect_acausal_timestamp` | `inv_causal_time_order` | `[violation] Found an issue` |
| `step_defect_negative_overrides_positive` | `inv_precedence_deterministic` | `[violation] Found an issue` |
| `step_defect_blames_cochanged_test` | `inv_no_cochanged_test_blame` | `[violation] Found an issue` |
