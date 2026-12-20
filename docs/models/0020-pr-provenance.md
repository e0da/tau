---
id: model-0020-pr-provenance
kind: model
status: active
title: Formal Model of PR Provenance and Durable PR Record Retention
applies_to: repo
depends_on:
  - guide-model-to-ship
  - model-0019-rework-outcome-harvesting
evidence:
  - models/pr_provenance/pr_provenance.qnt
  - models/pr_provenance/pr_provenance_defects.qnt
  - py/tests/test_pr_provenance_model.py
---

# Formal Model of PR Provenance and Durable PR Record Retention

Level 2 Quint model for `e0da/tau#637` (Peel 1: formalizing PR provenance, head retention against force-push GC, fixup claim ordering, and durable off-repo PR record completeness before merging).

- **Model:** [pr_provenance.qnt](../../models/pr_provenance/pr_provenance.qnt)
- **Seeded defects:** [pr_provenance_defects.qnt](../../models/pr_provenance/pr_provenance_defects.qnt)

## Scope & State Space

- **Monotonic heads & checks (`head_id`, `checks`):** Models a pull request lifecycle across discrete monotonic heads (`1..MAX_HEADS`), recording per-head check results (`{ passed, failed_names }`) and marking unretained older heads at risk of force-push garbage collection (`gc_risk_heads`).
- **Reviews & fixup claims (`reviews`, `review_seq`, `fix_claims`):** Models ordered reviews (`REQUEST_CHANGES` and `APPROVE`) and fixup claims (`{ target_head, claim_head }`) citing a later head that addresses an earlier failed check or change request.
- **Retention & off-repo snapshot (`retained_heads`, `snapshot_taken`, `snapshot_heads`, `snapshot_failed_checks`, `merged`):** Models pinning reviewed heads against GC and freezing all reviewed heads and failed check names into an immutable off-repo snapshot before merge.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `push_head` | Advances `head_id` (`head_id < MAX_HEADS`, not merged), records per-head check outcomes (including optional failed check names), and marks unretained older heads in `gc_risk_heads`. |
| `post_review` | Posts `REQUEST_CHANGES` on the current head, or `APPROVE` on the current head only when there is no open `REQUEST_CHANGES` on the current head and `head_id` is strictly greater than every prior `REQUEST_CHANGES` head. |
| `post_fix_claim` | Records a fixup claim `{ target_head, claim_head: head_id }` citing a `target_head < head_id` that had a failed check or `REQUEST_CHANGES`. |
| `retain_head` | Pins a reviewed head in `retained_heads` and removes it from `gc_risk_heads` so force-push GC cannot drop it. |
| `take_snapshot` | Freezes all reviewed heads and all failed check names across all heads into the off-repo snapshot (`snapshot_taken = true`) and retains all reviewed heads. |
| `merge_pr` | Transitions `merged = true` only when the current head has an `APPROVE` review, the snapshot is up-to-date covering all reviewed heads and failed checks, and all reviewed heads are retained. |

## Invariants

1. `inv_snapshot_complete_at_merge` — Once merged, an off-repo snapshot has been taken and covers every reviewed head and every failed check name across all heads (`merged implies (snapshot_taken and all_reviewed_heads.subseteq(snapshot_heads) and all_failed_checks.subseteq(snapshot_failed_checks))`).
2. `inv_approve_after_request_changes` — Every `APPROVE` review occurring after a `REQUEST_CHANGES` cites a strictly later head (`app.head_id > rc.head_id`).
3. `inv_fix_claim_cites_later_head` — Every fixup claim cites a `claim_head` strictly later than its `target_head` (`claim_head > target_head`).
4. `inv_reviewed_heads_retained` — Once merged, every reviewed head is present in `retained_heads` (`merged implies all_reviewed_heads.subseteq(retained_heads)`).

## Verification & Seeded-Defect Counterexamples

### Bounded Simulation (`quint run --backend=rust`)

```bash
quint run --backend=rust --max-samples=2000 --max-steps=20 --invariant=inv_all \
  models/pr_provenance/pr_provenance.qnt
```

Result: `[ok] No violation found` across 2,000 randomized traces (max 20 steps) under bounded simulation. (Bounded randomized simulation checks finite traces rather than an unbounded proof; Apalache symbolic verification is not claimed here.)

Every invariant is verified load-bearing via 1-to-1 concrete counterexamples in `pr_provenance_defects.qnt` (each defect violates its target invariant while preserving the other three):

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_merge_without_snapshot` | `inv_snapshot_complete_at_merge` | `[violation] Found an issue` |
| `step_defect_approve_same_head_after_rc` | `inv_approve_after_request_changes` | `[violation] Found an issue` |
| `step_defect_fix_claim_same_head` | `inv_fix_claim_cites_later_head` | `[violation] Found an issue` |
| `step_defect_merge_unretained_reviewed_head` | `inv_reviewed_heads_retained` | `[violation] Found an issue` |
