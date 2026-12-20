// Seeded-defect companion for pr_provenance.qnt (e0da/tau#637).
//
// Each `step_defect_*` action introduces one intentional violation of its
// target invariant (1-to-1 with the 4 invariants) while preserving the other 3,
// confirming every invariant is load-bearing.

module pr_provenance_defects {
  import pr_provenance.* from "./pr_provenance"

  // Defect 1: Merge proceeds without taking an off-repo snapshot.
  // -> violates inv_snapshot_complete_at_merge
  action step_defect_merge_without_snapshot = all {
    head_id' = 1,
    checks' = checks,
    reviews' = Set({ head_id: 1, kind: APPROVE, seq: 1 }),
    review_seq' = 1,
    fix_claims' = fix_claims,
    retained_heads' = Set(1),
    gc_risk_heads' = Set(),
    merged' = true,
    snapshot_taken' = false,
    snapshot_heads' = Set(),
    snapshot_failed_checks' = Set(),
  }

  // Defect 2: APPROVE is posted on the same head after REQUEST_CHANGES.
  // -> violates inv_approve_after_request_changes
  action step_defect_approve_same_head_after_rc = all {
    head_id' = 1,
    checks' = checks,
    reviews' = Set(
      { head_id: 1, kind: REQUEST_CHANGES, seq: 1 },
      { head_id: 1, kind: APPROVE, seq: 2 },
    ),
    review_seq' = 2,
    fix_claims' = fix_claims,
    retained_heads' = retained_heads,
    gc_risk_heads' = gc_risk_heads,
    merged' = false,
    snapshot_taken' = snapshot_taken,
    snapshot_heads' = snapshot_heads,
    snapshot_failed_checks' = snapshot_failed_checks,
  }

  // Defect 3: Fixup claim cites the same head as the target head.
  // -> violates inv_fix_claim_cites_later_head
  action step_defect_fix_claim_same_head = all {
    head_id' = 1,
    checks' = checks,
    reviews' = reviews,
    review_seq' = review_seq,
    fix_claims' = Set({ target_head: 1, claim_head: 1 }),
    retained_heads' = retained_heads,
    gc_risk_heads' = gc_risk_heads,
    merged' = false,
    snapshot_taken' = snapshot_taken,
    snapshot_heads' = snapshot_heads,
    snapshot_failed_checks' = snapshot_failed_checks,
  }

  // Defect 4: Merge proceeds with an up-to-date snapshot but an unretained reviewed head.
  // -> violates inv_reviewed_heads_retained
  action step_defect_merge_unretained_reviewed_head = all {
    head_id' = 1,
    checks' = checks,
    reviews' = Set({ head_id: 1, kind: APPROVE, seq: 1 }),
    review_seq' = 1,
    fix_claims' = fix_claims,
    retained_heads' = Set(),
    gc_risk_heads' = Set(1),
    merged' = true,
    snapshot_taken' = true,
    snapshot_heads' = Set(1),
    snapshot_failed_checks' = all_failed_checks,
  }
}
