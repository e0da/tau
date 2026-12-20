// Seeded-defect companion for rework_outcome_harvesting.qnt (e0da/tau#601).
//
// Each `step_defect_*` action introduces one intentional violation of an
// invariant (1-to-1 with the 6 invariants) so Apalache / Quint proves every
// invariant is load-bearing.

module rework_outcome_harvesting_defects {
  import rework_outcome_harvesting.* from "./rework_outcome_harvesting"

  // Defect 1: post_review_blocker_fix binds to fix_sha instead of reviewed_sha
  // -> violates inv_prefix_sha_binding
  action step_defect_wrong_sha_binding = {
    val rec: OutcomeRecord = {
      target_sha: "sha_fix",
      target_path: "py/tau/a.py",
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: 5,
      event_ts: 10,
      now_ts: 10,
      churn_kind: SUBSTANTIVE,
      is_test_file: false,
      pr_has_prod_file: true,
      provenance: POST_REVIEW_BLOCKER_FIX,
      label: HIGH,
      emitted: true,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Defect 2: Cosmetic follow-up PR emits a HIGH defect outcome
  // -> violates inv_cosmetic_churn_excluded
  action step_defect_cosmetic_churn_high = {
    val rec: OutcomeRecord = {
      target_sha: "sha_merge",
      target_path: "py/tau/a.py",
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: 5,
      event_ts: 12,
      now_ts: 12,
      churn_kind: COSMETIC,
      is_test_file: false,
      pr_has_prod_file: true,
      provenance: POST_MERGE_FIX_OR_REVERT,
      label: HIGH,
      emitted: true,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Defect 3: Clean merge with age < 14 days emitted as confirmed clean LOW
  // -> violates inv_right_censoring
  action step_defect_premature_clean_negative = {
    val rec: OutcomeRecord = {
      target_sha: "sha_merge",
      target_path: "py/tau/a.py",
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: 10,
      event_ts: 17,
      now_ts: 17,
      churn_kind: NOT_APPLICABLE,
      is_test_file: false,
      pr_has_prod_file: true,
      provenance: CLEAN_MATURED,
      label: LOW,
      emitted: true,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Defect 4: Rework event with event_ts <= target_ts labels target as HIGH
  // -> violates inv_causal_time_order
  action step_defect_acausal_timestamp = {
    val rec: OutcomeRecord = {
      target_sha: "sha_merge",
      target_path: "py/tau/a.py",
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: 10,
      event_ts: 10,
      now_ts: 10,
      churn_kind: SUBSTANTIVE,
      is_test_file: false,
      pr_has_prod_file: true,
      provenance: POST_MERGE_FIX_OR_REVERT,
      label: HIGH,
      emitted: true,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }

  // Defect 5: Clean negative overrides positive rework (or lower tier beats higher tier)
  // -> violates inv_precedence_deterministic
  action step_defect_negative_overrides_positive = {
    val rec: ResolutionRecord = {
      target_sha: "sha_merge",
      target_path: "py/tau/a.py",
      candidates: Set(LINKED_MISS_ISSUE, CLEAN_MATURED),
      winner_provenance: CLEAN_MATURED,
      winner_label: LOW,
    }
    all {
      outcomes' = outcomes,
      resolutions' = resolutions.union(Set(rec)),
    }
  }

  // Defect 6: Co-changed test file in a prod+test fix PR is blamed as post_merge_fix_or_revert
  // -> violates inv_no_cochanged_test_blame
  action step_defect_blames_cochanged_test = {
    val rec: OutcomeRecord = {
      target_sha: "sha_merge",
      target_path: "py/tests/test_a.py",
      reviewed_sha: "sha_rev",
      fix_sha: "sha_fix",
      merge_sha: "sha_merge",
      target_ts: 5,
      event_ts: 12,
      now_ts: 12,
      churn_kind: SUBSTANTIVE,
      is_test_file: true,
      pr_has_prod_file: true,
      provenance: POST_MERGE_FIX_OR_REVERT,
      label: HIGH,
      emitted: true,
    }
    all {
      outcomes' = outcomes.union(Set(rec)),
      resolutions' = resolutions,
    }
  }
}
