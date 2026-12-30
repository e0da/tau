// -*- mode: Bluespec; -*-
// Seeded defect & fault-containment module for Model 0028 (#788).
//
// Proves every Model 0028 safety invariant is non-vacuous via 7 triads:
//   1. step_defect_<id> violates broken_invariant
//   2. step_mitigated_<id> preserves all_invariants
//   3. inv_progress_<id> (negated witness) is violated under step_mitigated_<id>

module fleet_ci_reactor_defects {
  import fleet_ci_reactor.* from "./fleet_ci_reactor"

  // Defect 1: Duplicate PR delivery after push creates a second generation instead of upserting gen 1.
  action defect_duplicate_push_pr_creates_extra_gen: bool = all {
    push_delivered,
    not(pr_delivered),
    rerequest_count == 0,
    current_gen == 1,
    pr_delivered' = true,
    ready_for_review_delivered' = ready_for_review_delivered,
    current_gen' = 2,
    generations' = generations.put(2, {
      queued_at: server_clock,
      verdict: "none",
      infra_retries: 0,
      infra_exhausted: false,
      lease_owner: "",
      lease_epoch: 0,
      lease_expires_at: 0,
      outbox_status: "none",
      external_id: 2,
    }),
    server_clock' = server_clock,
    workers' = workers,
    push_delivered' = push_delivered,
    rerequest_count' = rerequest_count,
    next_lease_epoch' = next_lease_epoch,
    max_epoch_seen' = max_epoch_seen,
    gh_runs_by_ext_id' = gh_runs_by_ext_id,
    gh_create_counts' = gh_create_counts,
    gh_publish_order' = gh_publish_order,
    gh_published_gen' = gh_published_gen,
    gh_gate_status' = gh_gate_status,
    rerequest_pending_sent' = rerequest_pending_sent,
    claim_history' = claim_history,
    pause_history' = pause_history,
    drained_cleanly' = drained_cleanly,
    verdict_commits' = verdict_commits,
    stale_rejections' = stale_rejections,
    uncertain_reconciled_count' = uncertain_reconciled_count,
  }

  // Defect 2: Tier-2 worker claims before grace window while Tier-1 is active and fresh.
  action defect_tier2_steals_before_grace_window: bool = {
    val g = generations.get(current_gen)
    val w2 = workers.get(W2)
    val epoch = next_lease_epoch
    all {
      current_gen >= 1,
      g.verdict == "none",
      g.lease_owner == "",
      w2.availability == "active",
      w2.active_lease_epoch == 0,
      higher_tier_active_and_fresh(workers, W2, server_clock),
      server_clock < g.queued_at + GRACE_WINDOW,
      workers' = workers.put(W2, { ...w2, active_lease_epoch: epoch }),
      generations' = generations.put(current_gen, {
        ...g,
        lease_owner: W2,
        lease_epoch: epoch,
        lease_expires_at: server_clock + LEASE_TTL,
      }),
      next_lease_epoch' = epoch + 1,
      max_epoch_seen' = epoch,
      claim_history' = claim_history.union(Set({
        gen_id: current_gen,
        claimed_by: W2,
        claimed_at: server_clock,
        queued_at: g.queued_at,
        higher_tier_active_fresh_at_claim: higher_tier_active_and_fresh(workers, W2, server_clock),
      })),
      server_clock' = server_clock,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      gh_runs_by_ext_id' = gh_runs_by_ext_id,
      gh_create_counts' = gh_create_counts,
      gh_publish_order' = gh_publish_order,
      gh_published_gen' = gh_published_gen,
      gh_gate_status' = gh_gate_status,
      rerequest_pending_sent' = rerequest_pending_sent,
      pause_history' = pause_history,
      drained_cleanly' = drained_cleanly,
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Defect 3: Pausing a busy worker aborts its live lease and jumps straight to "paused".
  action defect_pause_cancels_live_lease: bool = {
    val w1 = workers.get(W1)
    val g = generations.get(current_gen)
    all {
      current_gen >= 1,
      w1.availability == "active",
      w1.active_lease_epoch > 0,
      g.lease_owner == W1,
      workers' = workers.put(W1, { ...w1, availability: "paused", active_lease_epoch: 0 }),
      generations' = generations.put(current_gen, {
        ...g,
        lease_owner: "",
        lease_epoch: 0,
        lease_expires_at: 0,
      }),
      pause_history' = pause_history.union(Set({
        worker_id: W1,
        had_live_lease: true,
        lease_epoch_before: w1.active_lease_epoch,
        lease_epoch_after: 0,
        next_availability: "paused",
      })),
      server_clock' = server_clock,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      next_lease_epoch' = next_lease_epoch,
      max_epoch_seen' = max_epoch_seen,
      gh_runs_by_ext_id' = gh_runs_by_ext_id,
      gh_create_counts' = gh_create_counts,
      gh_publish_order' = gh_publish_order,
      gh_published_gen' = gh_published_gen,
      gh_gate_status' = gh_gate_status,
      rerequest_pending_sent' = rerequest_pending_sent,
      claim_history' = claim_history,
      drained_cleanly' = drained_cleanly,
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Defect 4: Former lease holder with stale epoch overwrites verdict after reclaim.
  action defect_stale_epoch_overwrites_verdict: bool = {
    val g = generations.get(current_gen)
    all {
      current_gen >= 1,
      g.lease_epoch >= 2,
      generations' = generations.put(current_gen, {
        ...g,
        verdict: "success",
        outbox_status: "pending",
      }),
      verdict_commits' = verdict_commits.union(Set({
        gen_id: current_gen,
        epoch: 1,
        worker: W1,
        verdict: "success",
        expected_epoch: g.lease_epoch,
        expected_worker: g.lease_owner,
        lease_unexpired: server_clock < g.lease_expires_at,
        prior_verdict: g.verdict,
      })),
      server_clock' = server_clock,
      workers' = workers,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      next_lease_epoch' = next_lease_epoch,
      max_epoch_seen' = max_epoch_seen,
      gh_runs_by_ext_id' = gh_runs_by_ext_id,
      gh_create_counts' = gh_create_counts,
      gh_publish_order' = gh_publish_order,
      gh_published_gen' = gh_published_gen,
      gh_gate_status' = gh_gate_status,
      rerequest_pending_sent' = rerequest_pending_sent,
      claim_history' = claim_history,
      pause_history' = pause_history,
      drained_cleanly' = drained_cleanly,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Defect 5: Broker blindly retries an uncertain create without reconciling external_id, duplicating Check Runs.
  action defect_uncertain_publish_duplicates_check_run: bool = {
    val g = generations.get(1)
    val prev_creates = if (gh_create_counts.keys().contains(g.external_id)) gh_create_counts.get(g.external_id) else 0
    all {
      generations.keys().contains(1),
      g.outbox_status == "uncertain",
      gh_runs_by_ext_id.keys().contains(g.external_id),
      generations' = generations.put(1, { ...g, outbox_status: "published" }),
      gh_create_counts' = gh_create_counts.put(g.external_id, prev_creates + 1),
      gh_publish_order' = gh_publish_order.append(1),
      server_clock' = server_clock,
      workers' = workers,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      next_lease_epoch' = next_lease_epoch,
      max_epoch_seen' = max_epoch_seen,
      gh_runs_by_ext_id' = gh_runs_by_ext_id,
      gh_published_gen' = gh_published_gen,
      gh_gate_status' = gh_gate_status,
      rerequest_pending_sent' = rerequest_pending_sent,
      claim_history' = claim_history,
      pause_history' = pause_history,
      drained_cleanly' = drained_cleanly,
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Defect 6: Exhausted infra retry budget emits a false-green "success" verdict.
  action defect_infra_exhaustion_reports_success: bool = {
    val g = generations.get(current_gen)
    val w = workers.get(g.lease_owner)
    all {
      current_gen >= 1,
      g.verdict == "none",
      g.infra_retries == MAX_INFRA_RETRIES,
      g.lease_owner != "",
      g.lease_epoch > 0,
      workers' = workers.put(g.lease_owner, { ...w, active_lease_epoch: 0 }),
      generations' = generations.put(current_gen, {
        ...g,
        infra_exhausted: true,
        verdict: "success",
        outbox_status: "pending",
        lease_owner: "",
        lease_epoch: 0,
        lease_expires_at: 0,
      }),
      server_clock' = server_clock,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      next_lease_epoch' = next_lease_epoch,
      max_epoch_seen' = max_epoch_seen,
      gh_runs_by_ext_id' = gh_runs_by_ext_id,
      gh_create_counts' = gh_create_counts,
      gh_publish_order' = gh_publish_order,
      gh_published_gen' = gh_published_gen,
      gh_gate_status' = gh_gate_status,
      rerequest_pending_sent' = rerequest_pending_sent,
      claim_history' = claim_history,
      pause_history' = pause_history,
      drained_cleanly' = drained_cleanly,
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Defect 7 (#842): ready_for_review on an already-green Draft PR creates a redundant generation 2.
  action defect_ready_for_review_creates_extra_gen: bool = all {
    pr_delivered,
    not(ready_for_review_delivered),
    rerequest_count == 0,
    current_gen == 1,
    generations.get(1).verdict == "success",
    gh_gate_status == "success",
    ready_for_review_delivered' = true,
    current_gen' = 2,
    generations' = generations.put(2, {
      queued_at: server_clock,
      verdict: "none",
      infra_retries: 0,
      infra_exhausted: false,
      lease_owner: "",
      lease_epoch: 0,
      lease_expires_at: 0,
      outbox_status: "none",
      external_id: 2,
    }),
    server_clock' = server_clock,
    workers' = workers,
    push_delivered' = push_delivered,
    pr_delivered' = pr_delivered,
    rerequest_count' = rerequest_count,
    next_lease_epoch' = next_lease_epoch,
    max_epoch_seen' = max_epoch_seen,
    gh_runs_by_ext_id' = gh_runs_by_ext_id,
    gh_create_counts' = gh_create_counts,
    gh_publish_order' = gh_publish_order,
    gh_published_gen' = gh_published_gen,
    gh_gate_status' = gh_gate_status,
    rerequest_pending_sent' = rerequest_pending_sent,
    claim_history' = claim_history,
    pause_history' = pause_history,
    drained_cleanly' = drained_cleanly,
    verdict_commits' = verdict_commits,
    stale_rejections' = stale_rejections,
    uncertain_reconciled_count' = uncertain_reconciled_count,
  }

  // --- Fault-containment step pairs ---

  action step_defect_duplicate_push_pr_creates_extra_gen = any {
    admit_push,
    defect_duplicate_push_pr_creates_extra_gen,
    stutter,
  }

  action step_mitigated_duplicate_push_pr_creates_extra_gen = step

  action step_defect_tier2_steals_before_grace_window = any {
    admit_push,
    defect_tier2_steals_before_grace_window,
    stutter,
  }

  action step_mitigated_tier2_steals_before_grace_window = step

  action step_defect_pause_cancels_live_lease = any {
    admit_push,
    claim_lease(W1),
    defect_pause_cancels_live_lease,
    stutter,
  }

  action step_mitigated_pause_cancels_live_lease = step

  action step_defect_stale_epoch_overwrites_verdict = any {
    admit_push,
    claim_lease(W1),
    tick_clock,
    claim_lease(W2),
    defect_stale_epoch_overwrites_verdict,
    stutter,
  }

  action step_mitigated_stale_epoch_overwrites_verdict = step

  action step_defect_uncertain_publish_duplicates_check_run = any {
    admit_push,
    claim_lease(W1),
    submit_test_verdict(W1, "success"),
    broker_publish_uncertain(1),
    defect_uncertain_publish_duplicates_check_run,
    stutter,
  }

  action step_mitigated_uncertain_publish_duplicates_check_run = step

  action step_defect_infra_exhaustion_reports_success = any {
    admit_push,
    claim_lease(W1),
    submit_infra_failure(W1),
    defect_infra_exhaustion_reports_success,
    stutter,
  }

  action step_mitigated_infra_exhaustion_reports_success = step

  action step_defect_ready_for_review_creates_extra_gen = any {
    admit_pr,
    claim_lease(W1),
    submit_test_verdict(W1, "success"),
    broker_publish_ok(1),
    defect_ready_for_review_creates_extra_gen,
    stutter,
  }

  action step_mitigated_ready_for_review_creates_extra_gen = step

  // --- Anti-deadlock progress witnesses (negated: violated when guarded system makes progress) ---

  // Witness 1: Push and PR both delivered without rerequest still converge on single generation 1.
  val inv_progress_duplicate_push_pr_creates_extra_gen: bool =
    not(
      push_delivered
      and pr_delivered
      and rerequest_count == 0
      and current_gen == 1
    )

  // Witness 2: Tier-2 worker legitimately claims a lease after grace window or Tier-1 pause/staleness.
  val inv_progress_tier2_steals_before_grace_window: bool =
    not(
      current_gen >= 1
      and generations.get(current_gen).lease_owner == W2
      and inv_priority_grace_respected
    )

  // Witness 3: Tier-1 worker pauses while holding a live lease (draining), then completes cleanly into paused.
  val inv_progress_pause_cancels_live_lease: bool =
    not(
      current_gen >= 1
      and drained_cleanly.contains(W1)
      and workers.get(W1).availability == "paused"
      and workers.get(W1).active_lease_epoch == 0
      and generations.get(1).verdict != "none"
      and inv_pause_drain_preserves_live_lease
    )

  // Witness 4: Expired lease is reclaimed with higher epoch, stale submission is fenced (409), and verdict commits.
  val inv_progress_stale_epoch_overwrites_verdict: bool =
    not(
      max_epoch_seen >= 2
      and stale_rejections >= 1
      and inv_stale_epoch_fenced
    )

  // Witness 5: Uncertain GitHub create is reconciled by external_id without duplicating Check Runs.
  val inv_progress_uncertain_publish_duplicates_check_run: bool =
    not(
      uncertain_reconciled_count >= 1
      and generations.keys().contains(1)
      and generations.get(1).outbox_status == "published"
      and inv_uncertain_create_reconciled
    )

  // Witness 6: Bounded infra retry exhaustion terminates cleanly as "infra_error" (never "success").
  val inv_progress_infra_exhaustion_reports_success: bool =
    not(
      generations.keys().contains(1)
      and generations.get(1).infra_exhausted
      and generations.get(1).verdict == "infra_error"
    )

  // Witness 7 (#842): ready_for_review on an already-green Draft PR keeps single generation 1 and green gate.
  val inv_progress_ready_for_review_creates_extra_gen: bool =
    not(
      pr_delivered
      and ready_for_review_delivered
      and rerequest_count == 0
      and current_gen == 1
      and gh_gate_status == "success"
    )

  // Additional BDD witness: Same-SHA rerequest creates gen 2 and transitions GitHub gate to pending.
  val inv_progress_rerequest_pending_gate: bool =
    not(
      current_gen == 2
      and rerequest_pending_sent
      and gh_gate_status == "pending"
    )
}
