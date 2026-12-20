// Formal model of PR provenance and durable off-repo snapshot retention (e0da/tau#637).
//
// Models a pull request lifecycle across discrete monotonic heads, per-head
// checks, reviews, fixup claims, head retention against force-push GC,
// immutable off-repo snapshots, and merge gating.

module pr_provenance {
  import basic_spells.* from "../spells/basic_spells"
  import tau_primitives.* from "../spells/tau_primitives"

  pure val MAX_HEADS: int = 5
  pure val REQUEST_CHANGES: str = "REQUEST_CHANGES"
  pure val APPROVE: str = "APPROVE"
  pure val CHECK_NAMES: Set[str] = Set("lint", "unit", "typecheck")

  type CheckResult = {
    passed: bool,
    failed_names: Set[str],
  }

  type Review = {
    head_id: int,
    kind: str,
    seq: int,
  }

  type FixClaim = {
    target_head: int,
    claim_head: int,
  }

  var head_id: int
  var checks: int -> CheckResult
  var reviews: Set[Review]
  var review_seq: int
  var fix_claims: Set[FixClaim]
  var retained_heads: Set[int]
  var gc_risk_heads: Set[int]
  var merged: bool
  var snapshot_taken: bool
  var snapshot_heads: Set[int]
  var snapshot_failed_checks: Set[str]

  val all_reviewed_heads: Set[int] =
    reviews.map(r => r.head_id)

  val all_failed_checks: Set[str] =
    checks.keys().fold(Set(), (acc, h) => acc.union(checks.get(h).failed_names))

  val all_rc_heads: Set[int] =
    reviews.filter(r => r.kind == REQUEST_CHANGES).map(r => r.head_id)

  def has_rc_on_head(h: int): bool =
    reviews.exists(r => r.head_id == h and r.kind == REQUEST_CHANGES)

  def has_approve_on_head(h: int): bool =
    reviews.exists(r => r.head_id == h and r.kind == APPROVE)

  def head_needs_fix(h: int): bool =
    has_rc_on_head(h) or (h.in(checks.keys()) and not(checks.get(h).passed))

  val snapshot_up_to_date: bool =
    snapshot_taken
      and all_reviewed_heads.subseteq(snapshot_heads)
      and all_failed_checks.subseteq(snapshot_failed_checks)

  action init = all {
    head_id' = 1,
    checks' = Map(1 -> { passed: true, failed_names: Set() }),
    reviews' = Set(),
    review_seq' = 0,
    fix_claims' = Set(),
    retained_heads' = Set(),
    gc_risk_heads' = Set(),
    merged' = false,
    snapshot_taken' = false,
    snapshot_heads' = Set(),
    snapshot_failed_checks' = Set(),
  }

  action push_head = {
    nondet failed = CHECK_NAMES.powerset().oneOf()
    val next_head = head_id + 1
    val unretained_older = 1.to(head_id).exclude(retained_heads)
    all {
      not(merged),
      head_id < MAX_HEADS,
      head_id' = next_head,
      checks' = checks.put(next_head, {
        passed: setIsEmpty(failed),
        failed_names: failed,
      }),
      gc_risk_heads' = gc_risk_heads.union(unretained_older),
      reviews' = reviews,
      review_seq' = review_seq,
      fix_claims' = fix_claims,
      retained_heads' = retained_heads,
      merged' = merged,
      snapshot_taken' = snapshot_taken,
      snapshot_heads' = snapshot_heads,
      snapshot_failed_checks' = snapshot_failed_checks,
    }
  }

  action post_request_changes = {
    val next_seq = review_seq + 1
    all {
      not(merged),
      reviews' = reviews.union(Set({
        head_id: head_id,
        kind: REQUEST_CHANGES,
        seq: next_seq,
      })),
      review_seq' = next_seq,
      head_id' = head_id,
      checks' = checks,
      fix_claims' = fix_claims,
      retained_heads' = retained_heads,
      gc_risk_heads' = gc_risk_heads,
      merged' = merged,
      snapshot_taken' = snapshot_taken,
      snapshot_heads' = snapshot_heads,
      snapshot_failed_checks' = snapshot_failed_checks,
    }
  }

  action post_approve = {
    val next_seq = review_seq + 1
    all {
      not(merged),
      not(has_rc_on_head(head_id)),
      all_rc_heads.forall(rc_h => head_id > rc_h),
      reviews' = reviews.union(Set({
        head_id: head_id,
        kind: APPROVE,
        seq: next_seq,
      })),
      review_seq' = next_seq,
      head_id' = head_id,
      checks' = checks,
      fix_claims' = fix_claims,
      retained_heads' = retained_heads,
      gc_risk_heads' = gc_risk_heads,
      merged' = merged,
      snapshot_taken' = snapshot_taken,
      snapshot_heads' = snapshot_heads,
      snapshot_failed_checks' = snapshot_failed_checks,
    }
  }

  action post_review = any {
    post_request_changes,
    post_approve,
  }

  action post_fix_claim = {
    val eligible_targets = 1.to(head_id - 1).filter(h => head_needs_fix(h))
    all {
      not(merged),
      setNonEmpty(eligible_targets),
      nondet target = eligible_targets.oneOf()
      all {
        fix_claims' = fix_claims.union(Set({
          target_head: target,
          claim_head: head_id,
        })),
        head_id' = head_id,
        checks' = checks,
        reviews' = reviews,
        review_seq' = review_seq,
        retained_heads' = retained_heads,
        gc_risk_heads' = gc_risk_heads,
        merged' = merged,
        snapshot_taken' = snapshot_taken,
        snapshot_heads' = snapshot_heads,
        snapshot_failed_checks' = snapshot_failed_checks,
      }
    }
  }

  action retain_head = all {
    not(merged),
    all_reviewed_heads.size() > 0,
    nondet h = all_reviewed_heads.oneOf()
    all {
      retained_heads' = setAdd(retained_heads, h),
      gc_risk_heads' = setRemove(gc_risk_heads, h),
      head_id' = head_id,
      checks' = checks,
      reviews' = reviews,
      review_seq' = review_seq,
      fix_claims' = fix_claims,
      merged' = merged,
      snapshot_taken' = snapshot_taken,
      snapshot_heads' = snapshot_heads,
      snapshot_failed_checks' = snapshot_failed_checks,
    }
  }

  action take_snapshot = all {
    not(merged),
    snapshot_taken' = true,
    snapshot_heads' = snapshot_heads.union(all_reviewed_heads),
    snapshot_failed_checks' = snapshot_failed_checks.union(all_failed_checks),
    retained_heads' = retained_heads.union(all_reviewed_heads),
    gc_risk_heads' = gc_risk_heads.exclude(all_reviewed_heads),
    head_id' = head_id,
    checks' = checks,
    reviews' = reviews,
    review_seq' = review_seq,
    fix_claims' = fix_claims,
    merged' = merged,
  }

  action merge_pr = all {
    not(merged),
    has_approve_on_head(head_id),
    all_rc_heads.forall(rc_h => head_id > rc_h),
    checks.get(head_id).passed,
    snapshot_up_to_date,
    all_reviewed_heads.subseteq(retained_heads),
    merged' = true,
    head_id' = head_id,
    checks' = checks,
    reviews' = reviews,
    review_seq' = review_seq,
    fix_claims' = fix_claims,
    retained_heads' = retained_heads,
    gc_risk_heads' = gc_risk_heads,
    snapshot_taken' = snapshot_taken,
    snapshot_heads' = snapshot_heads,
    snapshot_failed_checks' = snapshot_failed_checks,
  }

  action step = any {
    push_head,
    post_review,
    post_fix_claim,
    retain_head,
    take_snapshot,
    merge_pr,
  }

  // Invariant 1: Merge requires an up-to-date snapshot covering all reviewed heads and failed checks.
  val inv_snapshot_complete_at_merge: bool =
    merged implies (
      snapshot_taken
        and all_reviewed_heads.subseteq(snapshot_heads)
        and all_failed_checks.subseteq(snapshot_failed_checks)
    )

  // Invariant 2: Every APPROVE occurring after a REQUEST_CHANGES cites a strictly later head.
  val inv_approve_after_request_changes: bool =
    reviews.filter(r => r.kind == APPROVE).forall(app =>
      reviews.filter(r => r.kind == REQUEST_CHANGES).forall(rc =>
        is_monotonic_advance(rc.seq, app.seq) implies is_monotonic_advance(rc.head_id, app.head_id)
      )
    )

  // Invariant 3: Every fixup claim cites a claim_head strictly later than its target_head.
  val inv_fix_claim_cites_later_head: bool =
    fix_claims.forall(c => is_monotonic_advance(c.target_head, c.claim_head))

  // Invariant 4: Every reviewed head is retained before merge so force-push GC cannot drop it.
  val inv_reviewed_heads_retained: bool =
    merged implies all_reviewed_heads.subseteq(retained_heads)

  val inv_all: bool = and {
    inv_snapshot_complete_at_merge,
    inv_approve_after_request_changes,
    inv_fix_claim_cites_later_head,
    inv_reviewed_heads_retained,
  }
}
