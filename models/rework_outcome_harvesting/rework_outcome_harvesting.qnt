// Level 2 Quint Model: GitHub Rework Outcome Harvesting (e0da/tau#601)
//
// Models temporal, provenance, and RA-SZZ invariants of GitHub rework outcome
// harvesting before merging any rework-harvester implementation:
//   1. Pre-fix SHA binding (inv_prefix_sha_binding):
//      Every post_review_blocker_fix outcome binds to reviewed_sha,
//      NEVER to fix_sha or merge_sha.
//   2. RA-SZZ cosmetic-churn exclusion (inv_cosmetic_churn_excluded):
//      Cosmetic/lint/formatting/docs-only follow-ups NEVER produce a high
//      defect outcome.
//   3. Right-censoring safety (inv_right_censoring):
//      A clean merge with age < maturity_days (14) is NEVER emitted as a
//      confirmed clean low negative (only unmatured/omitted).
//   4. Causal time ordering (inv_causal_time_order):
//      A rework event whose timestamp is earlier than or equal to the target
//      commit/merge timestamp NEVER labels that target.
//   5. Positive-dominates-negative & tier precedence (inv_precedence_deterministic):
//      When multiple valid signals hit the same (sha, path), positive rework
//      strictly dominates any clean low negative and the highest-confidence
//      provenance tier (linked_miss_issue > post_review_blocker_fix >
//      post_merge_fix_or_revert > clean_matured) wins deterministically.
//   6. Co-changed test exclusion (inv_no_cochanged_test_blame):
//      When a fix:/revert PR touches at least one non-test (production) file
//      alongside test files, co-changed test files are NEVER blamed as
//      post_merge_fix_or_revert (test-only fix PRs still blame their test files).

module rework_outcome_harvesting {
  // -------------------------------------------------------------------------
  // Constants & Types
  // -------------------------------------------------------------------------

  pure val MATURITY_DAYS: int = 14

  // Outcome labels
  pure val HIGH: str = "high"
  pure val LOW: str = "low"
  pure val OMITTED: str = "omitted"

  // Provenance tiers (ordered highest-confidence to lowest)
  pure val LINKED_MISS_ISSUE: str = "linked_miss_issue"
  pure val POST_REVIEW_BLOCKER_FIX: str = "post_review_blocker_fix"
  pure val POST_MERGE_FIX_OR_REVERT: str = "post_merge_fix_or_revert"
  pure val CLEAN_MATURED: str = "clean_matured"
  pure val NONE_PROVENANCE: str = "none"

  // RA-SZZ churn kinds
  pure val SUBSTANTIVE: str = "substantive"
  pure val COSMETIC: str = "cosmetic"
  pure val NOT_APPLICABLE: str = "n/a"

  // Review states
  pure val REQUEST_CHANGES: str = "REQUEST_CHANGES"
  pure val APPROVED: str = "APPROVED"

  // Bounded domain sets for model checking
  pure val SHAS: Set[str] = Set("sha_rev", "sha_fix", "sha_merge")
  pure val PROD_PATHS: Set[str] = Set("py/tau/a.py", "py/tau/b.py")
  pure val TEST_PATHS: Set[str] = Set("py/tests/test_a.py")
  pure val PATHS: Set[str] = PROD_PATHS.union(TEST_PATHS)
  pure val PROVENANCE_TIERS: Set[str] = Set(
    LINKED_MISS_ISSUE,
    POST_REVIEW_BLOCKER_FIX,
    POST_MERGE_FIX_OR_REVERT,
    CLEAN_MATURED
  )

  type OutcomeRecord = {
    target_sha: str,
    target_path: str,
    reviewed_sha: str,
    fix_sha: str,
    merge_sha: str,
    target_ts: int,
    event_ts: int,
    now_ts: int,
    churn_kind: str,       // SUBSTANTIVE | COSMETIC | NOT_APPLICABLE
    is_test_file: bool,    // true when target_path is a test file
    pr_has_prod_file: bool,// true when the fix PR also touched at least one non-test file
    provenance: str,       // PROVENANCE_TIERS | NONE_PROVENANCE
    label: str,            // HIGH | LOW | OMITTED
    emitted: bool,
  }

  type ResolutionRecord = {
    target_sha: str,
    target_path: str,
    candidates: Set[str],  // non-empty subset of PROVENANCE_TIERS
    winner_provenance: str,
    winner_label: str,     // HIGH | LOW
  }

  // -------------------------------------------------------------------------
  // Pure Domain Helpers
  // -------------------------------------------------------------------------

  pure def is_test_file(path: str): bool =
    TEST_PATHS.contains(path)

  pure def tier_rank(prov: str): int =
    if (prov == LINKED_MISS_ISSUE) 4
    else if (prov == POST_REVIEW_BLOCKER_FIX) 3
    else if (prov == POST_MERGE_FIX_OR_REVERT) 2
    else if (prov == CLEAN_MATURED) 1
    else 0

  pure def label_for_provenance(prov: str): str =
    if (prov == CLEAN_MATURED) LOW
    else if (prov == NONE_PROVENANCE) OMITTED
    else HIGH

  pure def resolve_winner(cands: Set[str]): str =
    if (cands.contains(LINKED_MISS_ISSUE)) LINKED_MISS_ISSUE
    else if (cands.contains(POST_REVIEW_BLOCKER_FIX)) POST_REVIEW_BLOCKER_FIX
    else if (cands.contains(POST_MERGE_FIX_OR_REVERT)) POST_MERGE_FIX_OR_REVERT
    else CLEAN_MATURED

  // -------------------------------------------------------------------------
  // State Variables
  // -------------------------------------------------------------------------

  var outcomes: Set[OutcomeRecord]
  var resolutions: Set[ResolutionRecord]

  // -------------------------------------------------------------------------
  // Initialization
  // -------------------------------------------------------------------------

  action init = all {
    outcomes' = Set(),
    resolutions' = Set(),
  }

  // -------------------------------------------------------------------------
  // Actions
  // -------------------------------------------------------------------------

  // Action 1: Harvest a post-review REQUEST_CHANGES blocker fix.
  // Must bind strictly to reviewed_sha (never fix_sha or merge_sha),
  // and only when the review/fix event occurs strictly after reviewed_ts.
  action harvest_post_review_blocker = {
    nondet path = oneOf(PATHS)
    nondet review_state = oneOf(Set(REQUEST_CHANGES, APPROVED))
    nondet reviewed_ts = oneOf(Set(1, 5, 10))
    nondet event_ts = oneOf(Set(1, 5, 10, 12, 15))
    val valid = review_state == REQUEST_CHANGES and event_ts > reviewed_ts
    val rec: OutcomeRecord = {
      target_sha: "sha_rev",
      target_path: path,
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: reviewed_ts,
      event_ts: event_ts,
      now_ts: event_ts,
      churn_kind: SUBSTANTIVE,
      is_test_file: is_test_file(path),
      pr_has_prod_file: not(is_test_file(path)),
      provenance: if (valid) POST_REVIEW_BLOCKER_FIX else NONE_PROVENANCE,
      label: if (valid) HIGH else OMITTED,
      emitted: valid,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Action 2: Harvest a post-merge follow-up PR (RA-SZZ substantive vs cosmetic).
  // Cosmetic/lint/formatting/docs-only follow-ups are excluded (never HIGH).
  // Co-changed test files in a mixed prod+test fix PR are excluded (never blamed);
  // test-only fix PRs still blame their test files.
  // Follow-up timestamp must be strictly after merge_ts.
  action harvest_post_merge_followup = {
    nondet path = oneOf(PATHS)
    nondet churn = oneOf(Set(SUBSTANTIVE, COSMETIC))
    nondet merge_ts = oneOf(Set(5, 10, 15))
    nondet followup_ts = oneOf(Set(5, 10, 15, 20, 25))
    nondet pr_has_prod = oneOf(Set(true, false))
    val test_file = is_test_file(path)
    val effective_pr_has_prod = if (not(test_file)) true else pr_has_prod
    val cochanged_test = test_file and effective_pr_has_prod
    val valid = churn == SUBSTANTIVE and followup_ts > merge_ts and not(cochanged_test)
    val rec: OutcomeRecord = {
      target_sha: "sha_merge",
      target_path: path,
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: merge_ts,
      event_ts: followup_ts,
      now_ts: followup_ts,
      churn_kind: churn,
      is_test_file: test_file,
      pr_has_prod_file: effective_pr_has_prod,
      provenance: if (valid) POST_MERGE_FIX_OR_REVERT else NONE_PROVENANCE,
      label: if (valid) HIGH else OMITTED,
      emitted: valid,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Action 3: Harvest a revert or linked miss-labelled issue.
  // Causal time ordering: event_ts must be strictly greater than merge_ts.
  // For post_merge_fix_or_revert, co-changed test files in mixed prod+test PRs are excluded.
  action harvest_revert_or_miss_issue = {
    nondet path = oneOf(PATHS)
    nondet prov = oneOf(Set(LINKED_MISS_ISSUE, POST_MERGE_FIX_OR_REVERT))
    nondet merge_ts = oneOf(Set(5, 10, 15))
    nondet event_ts = oneOf(Set(5, 10, 15, 20, 30))
    nondet pr_has_prod = oneOf(Set(true, false))
    val test_file = is_test_file(path)
    val effective_pr_has_prod = if (not(test_file)) true else pr_has_prod
    val cochanged_test = prov == POST_MERGE_FIX_OR_REVERT and test_file and effective_pr_has_prod
    val valid = event_ts > merge_ts and not(cochanged_test)
    val rec: OutcomeRecord = {
      target_sha: "sha_merge",
      target_path: path,
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: merge_ts,
      event_ts: event_ts,
      now_ts: event_ts,
      churn_kind: NOT_APPLICABLE,
      is_test_file: test_file,
      pr_has_prod_file: effective_pr_has_prod,
      provenance: if (valid) prov else NONE_PROVENANCE,
      label: if (valid) HIGH else OMITTED,
      emitted: valid,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Action 4: Harvest a clean merge negative (right-censoring safe).
  // Emitted as confirmed clean LOW only when age = now_ts - merge_ts >= MATURITY_DAYS.
  action harvest_clean_merge = {
    nondet path = oneOf(PATHS)
    nondet merge_ts = oneOf(Set(1, 5, 10))
    nondet now_ts = oneOf(Set(5, 10, 14, 15, 24, 30))
    val matured = now_ts - merge_ts >= MATURITY_DAYS
    val rec: OutcomeRecord = {
      target_sha: "sha_merge",
      target_path: path,
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: merge_ts,
      event_ts: now_ts,
      now_ts: now_ts,
      churn_kind: NOT_APPLICABLE,
      is_test_file: is_test_file(path),
      pr_has_prod_file: not(is_test_file(path)),
      provenance: if (matured) CLEAN_MATURED else NONE_PROVENANCE,
      label: if (matured) LOW else OMITTED,
      emitted: matured,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Action 5: Resolve multiple valid signals hitting the same (sha, path).
  // Positive rework strictly dominates clean_matured, and highest-confidence
  // provenance tier wins deterministically.
  action resolve_target_signals = {
    nondet sha = oneOf(SHAS)
    nondet path = oneOf(PATHS)
    nondet has_miss = oneOf(Set(true, false))
    nondet has_blocker = oneOf(Set(true, false))
    nondet has_post_merge = oneOf(Set(true, false))
    nondet has_clean = oneOf(Set(true, false))
    val cands = Set()
      .union(if (has_miss) Set(LINKED_MISS_ISSUE) else Set())
      .union(if (has_blocker) Set(POST_REVIEW_BLOCKER_FIX) else Set())
      .union(if (has_post_merge) Set(POST_MERGE_FIX_OR_REVERT) else Set())
      .union(if (has_clean) Set(CLEAN_MATURED) else Set())
    all {
      cands.size() > 0,
      val winner = resolve_winner(cands)
      val rec: ResolutionRecord = {
        target_sha: sha,
        target_path: path,
        candidates: cands,
        winner_provenance: winner,
        winner_label: label_for_provenance(winner),
      }
      all {
        outcomes' = outcomes,
        resolutions' = resolutions.union(Set(rec)),
      }
    }
  }

  action step = any {
    harvest_post_review_blocker,
    harvest_post_merge_followup,
    harvest_revert_or_miss_issue,
    harvest_clean_merge,
    resolve_target_signals,
  }

  // -------------------------------------------------------------------------
  // Safety Invariants
  // -------------------------------------------------------------------------

  // 1. Pre-fix SHA binding: every post_review_blocker_fix outcome binds to
  //    reviewed_sha, NEVER to fix_sha or merge_sha.
  val inv_prefix_sha_binding: bool =
    outcomes.forall(o =>
      (o.emitted and o.provenance == POST_REVIEW_BLOCKER_FIX) implies (
        o.target_sha == o.reviewed_sha and
        o.target_sha != o.fix_sha and
        o.target_sha != o.merge_sha
      )
    )

  // 2. RA-SZZ cosmetic-churn exclusion: cosmetic/lint/formatting/docs-only
  //    follow-ups NEVER produce a high defect outcome.
  val inv_cosmetic_churn_excluded: bool =
    outcomes.forall(o =>
      o.churn_kind == COSMETIC implies (
        o.label != HIGH and not(o.emitted)
      )
    )

  // 3. Right-censoring safety: a clean merge with age < maturity_days is NEVER
  //    emitted as a confirmed clean low negative (only unmatured/omitted).
  val inv_right_censoring: bool =
    outcomes.forall(o =>
      (o.emitted and (o.provenance == CLEAN_MATURED or o.label == LOW)) implies (
        o.now_ts - o.target_ts >= MATURITY_DAYS
      )
    )

  // 4. Causal time ordering: a rework event whose timestamp is earlier than or
  //    equal to the target commit/merge timestamp NEVER labels that target.
  val inv_causal_time_order: bool =
    outcomes.forall(o =>
      (o.emitted and o.label == HIGH) implies (
        o.event_ts > o.target_ts
      )
    )

  // 5. Positive-dominates-negative & tier precedence: when multiple valid
  //    signals hit the same (sha, path), positive rework strictly dominates
  //    any clean low negative and the highest-confidence provenance tier wins
  //    deterministically.
  val inv_precedence_deterministic: bool =
    resolutions.forall(r => {
      val has_positive = r.candidates.exists(c => label_for_provenance(c) == HIGH)
      and {
        r.candidates.contains(r.winner_provenance),
        r.candidates.forall(c => tier_rank(r.winner_provenance) >= tier_rank(c)),
        r.winner_label == label_for_provenance(r.winner_provenance),
        has_positive implies r.winner_label == HIGH,
      }
    })

  // 6. Co-changed test exclusion: when a post_merge_fix_or_revert PR touches
  //    at least one non-test (production) file alongside test files, co-changed
  //    test files are NEVER blamed as defective (test-only fix PRs still blame
  //    their test files).
  val inv_no_cochanged_test_blame: bool =
    outcomes.forall(o =>
      (o.emitted and o.provenance == POST_MERGE_FIX_OR_REVERT and o.is_test_file) implies (
        not(o.pr_has_prod_file)
      )
    )

  val inv_all: bool = and {
    inv_prefix_sha_binding,
    inv_cosmetic_churn_excluded,
    inv_right_censoring,
    inv_causal_time_order,
    inv_precedence_deterministic,
    inv_no_cochanged_test_blame,
  }
}
