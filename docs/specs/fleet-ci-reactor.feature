Feature: Event-Driven Fleet CI Reactor with Priority Failover (#788)
  As a maintainer
  I want private-repository CI jobs scheduled across priority-tiered fleet workers with durable leases, non-destructive pause drain, stale-epoch fencing, and external_id Check Run reconciliation
  So that routine private CI uses zero GitHub Actions minutes and merge gates rely on independent, exact-commit verification

  Scenario: Duplicate push and pull request delivery upserts a single initial generation
    Given the Model 0028 fleet CI reactor is initialized
    When both push and pull request deliveries arrive for the same job key without a rerequest
    Then the model reaches the "inv_progress_duplicate_push_pr_creates_extra_gen" outcome
    And the safety invariant "inv_dedup_single_initial_gen" holds

  Scenario: Same-SHA rerequest creates a new generation and transitions the merge gate to pending
    Given the Model 0028 fleet CI reactor is initialized
    When an authenticated same-SHA rerequest arrives after generation 1 completes
    Then the model reaches the "inv_progress_rerequest_pending_gate" outcome
    And the safety invariant "inv_rerequest_pending_blocks_stale_green" holds

  Scenario: Pausing a busy Tier-1 worker drains its live lease while unlocking immediate Tier-2 fallback
    Given the Model 0028 fleet CI reactor is initialized
    When a busy Tier-1 worker is paused and completes its active lease into paused state
    Then the model reaches the "inv_progress_pause_cancels_live_lease" outcome
    And the safety invariant "inv_pause_drain_preserves_live_lease" holds

  Scenario: Tier-2 worker claims queued work only after grace window or Tier-1 unavailability
    Given the Model 0028 fleet CI reactor is initialized
    When Tier-2 competes for a queued generation under priority failover rules
    Then the model reaches the "inv_progress_tier2_steals_before_grace_window" outcome
    And the safety invariant "inv_priority_grace_respected" holds

  Scenario: Expired-lease stale-epoch submission is fenced with 409 conflict
    Given the Model 0028 fleet CI reactor is initialized
    When a lease expires and is reclaimed with a higher monotonic lease_epoch while the former owner submits a stale verdict
    Then the model reaches the "inv_progress_stale_epoch_overwrites_verdict" outcome
    And the safety invariant "inv_stale_epoch_fenced" holds

  Scenario: Uncertain GitHub Check Run create is reconciled by external_id without duplicate runs
    Given the Model 0028 fleet CI reactor is initialized
    When a GitHub Check Run create response is lost and the broker reconciles by external_id
    Then the model reaches the "inv_progress_uncertain_publish_duplicates_check_run" outcome
    And the safety invariant "inv_uncertain_create_reconciled" holds

  Scenario: Bounded infrastructure retry exhaustion terminates as infra error and never passes
    Given the Model 0028 fleet CI reactor is initialized
    When recoverable infrastructure failures exhaust the bounded retry budget
    Then the model reaches the "inv_progress_infra_exhaustion_reports_success" outcome
    And the safety invariant "inv_infra_exhaustion_never_passes" holds

  Scenario: Ready-for-review on an already-green Draft PR reuses verified generation 1 without redundant full CI
    Given the Model 0028 fleet CI reactor is initialized
    When ready_for_review arrives after Draft PR generation 1 is already green on the same commit SHA
    Then the model reaches the "inv_progress_ready_for_review_creates_extra_gen" outcome
    And the safety invariant "inv_dedup_single_initial_gen" holds

  Scenario: Unchanged verified Draft CI inputs on ready_for_review reuse full CI while running ready-only guards
    Given a green verified Draft PR reactor state for commit "a"
    When ready_for_review is evaluated with commit "a", base_ref_changed false, workflow_def_changed false, and draft_had_skipped_required_jobs false
    Then full CI re-execution is not admitted
    And ready-only guards are required to run fresh
    And the reactor keeps a single verified generation

  Scenario: Changed head SHA on ready_for_review fails closed and requires fresh full CI
    Given a green verified Draft PR reactor state for commit "a"
    When ready_for_review is evaluated with commit "b", base_ref_changed false, workflow_def_changed false, and draft_had_skipped_required_jobs false
    Then full CI re-execution is admitted with reason containing "job_key"
    And ready-only guards are required to run fresh

  Scenario: Changed base ref on ready_for_review fails closed and requires fresh full CI
    Given a green verified Draft PR reactor state for commit "a"
    When ready_for_review is evaluated with commit "a", base_ref_changed true, workflow_def_changed false, and draft_had_skipped_required_jobs false
    Then full CI re-execution is admitted with reason containing "base"
    And ready-only guards are required to run fresh

  Scenario: Changed workflow definition on ready_for_review fails closed and requires fresh full CI
    Given a green verified Draft PR reactor state for commit "a"
    When ready_for_review is evaluated with commit "a", base_ref_changed false, workflow_def_changed true, and draft_had_skipped_required_jobs false
    Then full CI re-execution is admitted with reason containing "workflow"
    And ready-only guards are required to run fresh

  Scenario: Draft-skipped required jobs on ready_for_review fail closed and require fresh full CI
    Given a green verified Draft PR reactor state for commit "a"
    When ready_for_review is evaluated with commit "a", base_ref_changed false, workflow_def_changed false, and draft_had_skipped_required_jobs true
    Then full CI re-execution is admitted with reason containing "draft"
    And ready-only guards are required to run fresh

  Scenario: Unchanged failed Draft CI keeps its verdict and does not retry on Ready
    Given a failed Draft PR reactor state for commit "a"
    When ready_for_review is evaluated with commit "a", base_ref_changed false, workflow_def_changed false, and draft_had_skipped_required_jobs false
    Then full CI re-execution is not admitted
    And ready-only guards are required to run fresh
    And the reactor keeps the same generation with a "failure" gate
    And the decision does not verify green CI

  Scenario: Unchanged in-flight Draft CI continues without admitting duplicate work
    Given an in-flight Draft PR reactor state for commit "a"
    When ready_for_review is evaluated with commit "a", base_ref_changed false, workflow_def_changed false, and draft_had_skipped_required_jobs false
    Then full CI re-execution is not admitted
    And ready-only guards are required to run fresh
    And the reactor keeps the same generation with a "none" gate
    And the decision does not verify green CI

  Scenario: Unknown input equivalence does not reuse a green verdict
    Given a green verified Draft PR reactor state for commit "a"
    When ready_for_review is evaluated for commit "a" without input equivalence evidence
    Then full CI re-execution is admitted with reason containing "unproven"
    And ready-only guards are required to run fresh
    And the decision does not verify green CI
