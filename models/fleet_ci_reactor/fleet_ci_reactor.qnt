// -*- mode: Bluespec; -*-
// Model 0028: Event-Driven Fleet CI Reactor with Priority Failover (#788).
//
// Models:
//   - Deduplicated initial generation admission across push and pull request triggers
//   - Authenticated same-SHA rerequest creating sequential rerun_generation + pending gate transition
//   - Server-clock Postgres durability for worker registry, availability (active/draining/paused),
//     heartbeat freshness, failover grace window, and monotonic lease_epoch distinct from rerun_generation
//   - Non-destructive pause: active -> draining -> paused (never cancels live lease, immediately
//     unlocks Tier-2 fallback for queued work)
//   - Lease expiry reclaim and stale-epoch fencing (409 conflict on expired/wrong epoch)
//   - Bounded infrastructure retry exhaustion -> terminal infra_error (never passing)
//   - Broker-owned Check Run projection with external_id correlation reconciliation for uncertain creates

module fleet_ci_reactor {
  type WorkerState = {
    priority: int,
    availability: str,
    last_heartbeat: int,
    active_lease_epoch: int,
  }

  type GenState = {
    queued_at: int,
    verdict: str,
    infra_retries: int,
    infra_exhausted: bool,
    lease_owner: str,
    lease_epoch: int,
    lease_expires_at: int,
    outbox_status: str,
    external_id: int,
  }

  type ClaimRecord = {
    gen_id: int,
    claimed_by: str,
    claimed_at: int,
    queued_at: int,
    higher_tier_active_fresh_at_claim: bool,
  }

  type PauseRecord = {
    worker_id: str,
    had_live_lease: bool,
    lease_epoch_before: int,
    lease_epoch_after: int,
    next_availability: str,
  }

  type VerdictCommitRecord = {
    gen_id: int,
    epoch: int,
    worker: str,
    verdict: str,
    expected_epoch: int,
    expected_worker: str,
    lease_unexpired: bool,
    prior_verdict: str,
  }

  pure val W1: str = "ci_worker.tier1_primary"
  pure val W2: str = "ci_worker.tier2_fallback"
  pure val ALL_WORKERS: Set[str] = Set(W1, W2)

  pure val MAX_CLOCK: int = 8
  pure val MAX_GEN: int = 2
  pure val GRACE_WINDOW: int = 2
  pure val HEARTBEAT_TTL: int = 2
  pure val LEASE_TTL: int = 2
  pure val MAX_INFRA_RETRIES: int = 2

  var server_clock: int
  var workers: str -> WorkerState
  var push_delivered: bool
  var pr_delivered: bool
  var ready_for_review_delivered: bool
  var rerequest_count: int
  var current_gen: int
  var generations: int -> GenState
  var next_lease_epoch: int
  var max_epoch_seen: int

  // Broker & GitHub Check Run projection state
  var gh_runs_by_ext_id: int -> str
  var gh_create_counts: int -> int
  var gh_publish_order: List[int]
  var gh_published_gen: int
  var gh_gate_status: str
  var rerequest_pending_sent: bool

  // Transition history & progress witnesses recorded directly by reactor transitions
  var claim_history: Set[ClaimRecord]
  var pause_history: Set[PauseRecord]
  var drained_cleanly: Set[str]
  var verdict_commits: Set[VerdictCommitRecord]
  var stale_rejections: int
  var uncertain_reconciled_count: int

  // --- Pure policy predicates ---

  pure def is_fresh(w: WorkerState, now: int): bool =
    (now - w.last_heartbeat) <= HEARTBEAT_TTL

  pure def higher_tier_active_and_fresh(
    ws: str -> WorkerState,
    wid: str,
    now: int
  ): bool = {
    val my_prio = ws.get(wid).priority
    ALL_WORKERS.exists(other =>
      ws.get(other).priority < my_prio
      and ws.get(other).availability == "active"
      and is_fresh(ws.get(other), now)
    )
  }

  pure def lease_is_expired(g: GenState, now: int): bool =
    g.lease_owner != "" and now >= g.lease_expires_at

  pure def worker_eligible_for_gen(
    ws: str -> WorkerState,
    wid: str,
    g: GenState,
    now: int
  ): bool = {
    val w = ws.get(wid)
    all {
      ALL_WORKERS.contains(wid),
      w.availability == "active",
      is_fresh(w, now),
      w.active_lease_epoch == 0,
      g.verdict == "none",
      (g.lease_owner == "" or lease_is_expired(g, now)),
      (not(higher_tier_active_and_fresh(ws, wid, now))
        or now >= g.queued_at + GRACE_WINDOW),
    }
  }

  pure def any_prior_gen_uncertain(
    gens: int -> GenState,
    gen: int
  ): bool =
    gens.keys().exists(k => k < gen and gens.get(k).outbox_status == "uncertain")

  pure def any_prior_gen_unpublished(
    gens: int -> GenState,
    gen: int
  ): bool =
    gens.keys().exists(k => k < gen and gens.get(k).outbox_status != "published")

  // Refinement of the atomic broker action into journal claim and confirmation.
  pure def publication_transition(
    gens: int -> GenState, gen: int, target: str,
  ): { granted: bool, intents: int -> GenState } = {
    val intent = gens.get(gen)
    val prior_open = gens.keys().exists(k => {
      val status = gens.get(k).outbox_status
      k < gen and Set("pending", "uncertain").contains(status)
    })
    val allowed =
      (target == "uncertain" and intent.outbox_status == "pending")
      or (target == "published" and intent.outbox_status == "uncertain")
    val granted = allowed and not(prior_open)
    {
      granted: granted,
      intents: if (granted) gens.put(gen, { ...intent, outbox_status: target }) else gens,
    }
  }

  run exclusivePublicationClaimTest =
    init.then(admit_pr).then(claim_lease(W1)).then(submit_test_verdict(W1, "success"))
      .expect({
        val before = publication_transition(generations, 1, "published")
        val first = publication_transition(generations, 1, "uncertain")
        val again = publication_transition(first.intents, 1, "uncertain")
        val confirmed = publication_transition(again.intents, 1, "published")
        not(before.granted) and before.intents == generations
          and first.granted and first.intents.get(1).outbox_status == "uncertain"
          and not(again.granted) and again.intents == first.intents
          and confirmed.granted and confirmed.intents.get(1).outbox_status == "published"
      })

  run orderedPublicationClaimTest =
    init.then(admit_pr).then(claim_lease(W1)).then(submit_test_verdict(W1, "success"))
      .then(broker_publish_uncertain(1)).then(admit_rerequest)
      .then(claim_lease(W1)).then(submit_test_verdict(W1, "failure"))
      .expect(generations.get(1).outbox_status == "uncertain"
        and generations.get(2).outbox_status == "pending"
        and not(publication_transition(generations, 2, "uncertain").granted))
      .then(broker_reconcile_uncertain(1))
      .expect(generations.get(1).outbox_status == "published"
        and publication_transition(generations, 2, "uncertain").granted)

  run missingCheckDoesNotAuthorizeAnotherCreateTest =
    init.then(admit_pr).then(claim_lease(W1)).then(submit_test_verdict(W1, "success"))
      .then(broker_claim_without_result(1))
      .then(broker_reconcile_uncertain(1))
      .expect({
        val intent = generations.get(1)
        intent.outbox_status == "uncertain"
          and not(gh_runs_by_ext_id.keys().contains(intent.external_id))
          and not(publication_transition(generations, 1, "uncertain").granted)
      })

  pure def next_open_position(intents: int -> str, after: int): int =
    intents.keys().filter(i => i > after and Set("pending", "uncertain").contains(intents.get(i)))
      .fold(0, (first, i) => if (first == 0 or i < first) i else first)

  run unresolvedIntentDoesNotStarveIndependentJobTest = {
    val intents = Map(1 -> "uncertain", 2 -> "pending")
    val first = next_open_position(intents, 0)
    val second = next_open_position(intents, first)
    val afterPublish = intents.put(second, "published")
    all {
      first == 1,
      second == 2,
      next_open_position(afterPublish, second) == 0,
      next_open_position(afterPublish, 0) == 1,
    }
  }

  pure def sweep_cursor(read_ok: bool, continuation: int): int =
    if (read_ok) continuation else 0

  run restartSweepsDurableIntentsTest = {
    val open = Map(1 -> "uncertain", 2 -> "pending")
    val first = next_open_position(open, 0)
    val resumed = next_open_position(open, sweep_cursor(true, first))
    val restarted = next_open_position(open, sweep_cursor(false, resumed))
    all {
      first == 1,
      resumed == 2,
      restarted == 1,
      next_open_position(open.put(first, "published"), 0) == 2,
    }
  }

  pure def publication_opted_in(release_enabled: bool, private_repo: bool, opted_in: bool): bool =
    release_enabled and private_repo and opted_in

  run onlyOptedInPrivateRepositoriesPublishTest = all {
    publication_opted_in(true, true, true),
    not(publication_opted_in(false, true, true)),
    not(publication_opted_in(true, true, false)),
    not(publication_opted_in(true, false, true)),
  }

  // --- Initial state ---

  action init: bool = all {
    server_clock' = 0,
    workers' = Map(
      W1 -> {
        priority: 1,
        availability: "active",
        last_heartbeat: 0,
        active_lease_epoch: 0,
      },
      W2 -> {
        priority: 2,
        availability: "active",
        last_heartbeat: 0,
        active_lease_epoch: 0,
      }
    ),
    push_delivered' = false,
    pr_delivered' = false,
    ready_for_review_delivered' = false,
    rerequest_count' = 0,
    current_gen' = 0,
    generations' = Map(),
    next_lease_epoch' = 1,
    max_epoch_seen' = 0,
    gh_runs_by_ext_id' = Map(),
    gh_create_counts' = Map(),
    gh_publish_order' = List(),
    gh_published_gen' = 0,
    gh_gate_status' = "none",
    rerequest_pending_sent' = false,
    claim_history' = Set(),
    pause_history' = Set(),
    drained_cleanly' = Set(),
    verdict_commits' = Set(),
    stale_rejections' = 0,
    uncertain_reconciled_count' = 0,
  }

  // --- Guarded actions ---

  // Advance server clock by 1 tick.
  action tick_clock: bool = all {
    server_clock < MAX_CLOCK,
    server_clock' = server_clock + 1,
    workers' = workers,
    push_delivered' = push_delivered,
    pr_delivered' = pr_delivered,
    ready_for_review_delivered' = ready_for_review_delivered,
    rerequest_count' = rerequest_count,
    current_gen' = current_gen,
    generations' = generations,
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

  // Worker heartbeat refreshes last_heartbeat to server_clock.
  action heartbeat(wid: str): bool = {
    val w = workers.get(wid)
    all {
      ALL_WORKERS.contains(wid),
      w.last_heartbeat < server_clock,
      workers' = workers.put(wid, { ...w, last_heartbeat: server_clock }),
      server_clock' = server_clock,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      generations' = generations,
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

  // Push trigger upserts initial generation 1 idempotently.
  action admit_push: bool = all {
    not(push_delivered),
    push_delivered' = true,
    current_gen' = if (current_gen == 0) 1 else current_gen,
    generations' = if (generations.keys().contains(1)) generations else generations.put(1, {
      queued_at: server_clock,
      verdict: "none",
      infra_retries: 0,
      infra_exhausted: false,
      lease_owner: "",
      lease_epoch: 0,
      lease_expires_at: 0,
      outbox_status: "none",
      external_id: 1,
    }),
    server_clock' = server_clock,
    workers' = workers,
    pr_delivered' = pr_delivered,
    ready_for_review_delivered' = ready_for_review_delivered,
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

  // PR trigger upserts initial generation 1 idempotently (same job key).
  action admit_pr: bool = all {
    not(pr_delivered),
    pr_delivered' = true,
    ready_for_review_delivered' = ready_for_review_delivered,
    current_gen' = if (current_gen == 0) 1 else current_gen,
    generations' = if (generations.keys().contains(1)) generations else generations.put(1, {
      queued_at: server_clock,
      verdict: "none",
      infra_retries: 0,
      infra_exhausted: false,
      lease_owner: "",
      lease_epoch: 0,
      lease_expires_at: 0,
      outbox_status: "none",
      external_id: 1,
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

  def current_ci_is_verified_green(equivalence_proven: bool): bool =
    equivalence_proven
    and current_gen >= 1
    and generations.get(current_gen).verdict == "success"
    and generations.get(current_gen).outbox_status == "published"
    and gh_published_gen == current_gen
    and gh_gate_status == "success"

  // Each Ready reuse transition carries positive equivalence evidence for the job inputs.
  action deliver_ready_with_evidence(equivalence_proven: bool): bool = all {
    equivalence_proven,
    not(ready_for_review_delivered),
    pr_delivered,
    current_gen >= 1,
    ready_for_review_delivered' = true,
    server_clock' = server_clock,
    workers' = workers,
    push_delivered' = push_delivered,
    pr_delivered' = pr_delivered,
    rerequest_count' = rerequest_count,
    current_gen' = current_gen,
    generations' = generations,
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

  action deliver_ready_for_review: bool = deliver_ready_with_evidence(true)

  run readyKeepsInFlightGenerationTest =
    init.then(admit_pr).then(claim_lease(W1)).then(deliver_ready_for_review)
      .expect(current_gen == 1 and generations.get(1).lease_owner == W1
        and not(current_ci_is_verified_green(true)))

  run readyKeepsPublishedFailureTest =
    init.then(admit_pr).then(claim_lease(W1)).then(submit_test_verdict(W1, "failure"))
      .then(broker_publish_ok(1)).then(deliver_ready_for_review)
      .expect(current_gen == 1 and gh_gate_status == "failure"
        and not(current_ci_is_verified_green(true)))

  run priorGreenCannotAuthorizePendingGenerationTest =
    init.then(admit_pr).then(claim_lease(W1)).then(submit_test_verdict(W1, "success"))
      .then(broker_publish_ok(1)).then(admit_rerequest).then(deliver_ready_for_review)
      .expect(current_gen == 2 and gh_published_gen == 1
        and not(current_ci_is_verified_green(true)))

  run greenIsNotEvidenceWithoutProvenEquivalenceTest =
    init.then(admit_pr).then(claim_lease(W1)).then(submit_test_verdict(W1, "success"))
      .then(broker_publish_ok(1))
      .expect(current_ci_is_verified_green(true) and not(current_ci_is_verified_green(false)))

  // Authenticated same-SHA rerequest creates the next sequential generation.
  action admit_rerequest: bool = all {
    current_gen >= 1,
    current_gen < MAX_GEN,
    generations.get(current_gen).verdict != "none",
    rerequest_count' = rerequest_count + 1,
    current_gen' = current_gen + 1,
    generations' = generations.put(current_gen + 1, {
      queued_at: server_clock,
      verdict: "none",
      infra_retries: 0,
      infra_exhausted: false,
      lease_owner: "",
      lease_epoch: 0,
      lease_expires_at: 0,
      outbox_status: "none",
      external_id: current_gen + 1,
    }),
    rerequest_pending_sent' = false,
    server_clock' = server_clock,
    workers' = workers,
    push_delivered' = push_delivered,
    pr_delivered' = pr_delivered,
    ready_for_review_delivered' = ready_for_review_delivered,
    next_lease_epoch' = next_lease_epoch,
    max_epoch_seen' = max_epoch_seen,
    gh_runs_by_ext_id' = gh_runs_by_ext_id,
    gh_create_counts' = gh_create_counts,
    gh_publish_order' = gh_publish_order,
    gh_published_gen' = gh_published_gen,
    gh_gate_status' = gh_gate_status,
    claim_history' = claim_history,
    pause_history' = pause_history,
    drained_cleanly' = drained_cleanly,
    verdict_commits' = verdict_commits,
    stale_rejections' = stale_rejections,
    uncertain_reconciled_count' = uncertain_reconciled_count,
  }

  // Pause a worker: active -> draining if it holds a live lease, else active -> paused.
  // Never cancels a live lease; immediately excludes worker from higher-tier eligibility.
  action pause_worker(wid: str): bool = {
    val w = workers.get(wid)
    val had_live = w.active_lease_epoch > 0
    val next_avail = if (had_live) "draining" else "paused"
    all {
      ALL_WORKERS.contains(wid),
      w.availability == "active",
      workers' = workers.put(wid, { ...w, availability: next_avail }),
      pause_history' = pause_history.union(Set({
        worker_id: wid,
        had_live_lease: had_live,
        lease_epoch_before: w.active_lease_epoch,
        lease_epoch_after: w.active_lease_epoch,
        next_availability: next_avail,
      })),
      server_clock' = server_clock,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      generations' = generations,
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

  // Resume a paused or draining worker back to active.
  action resume_worker(wid: str): bool = {
    val w = workers.get(wid)
    all {
      ALL_WORKERS.contains(wid),
      w.availability != "active",
      workers' = workers.put(wid, { ...w, availability: "active", last_heartbeat: server_clock }),
      server_clock' = server_clock,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      generations' = generations,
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

  // Reclaim an expired lease: clears previous owner active_lease_epoch and transitions draining -> paused.
  action expire_lease: bool = {
    val g = generations.get(current_gen)
    val prev_owner = g.lease_owner
    val pw = workers.get(prev_owner)
    val was_draining = pw.availability == "draining"
    val next_pw_avail = if (was_draining) "paused" else pw.availability
    all {
      current_gen >= 1,
      g.verdict == "none",
      lease_is_expired(g, server_clock),
      workers' = workers.put(prev_owner, {
        ...pw,
        active_lease_epoch: 0,
        availability: next_pw_avail,
      }),
      generations' = generations.put(current_gen, {
        ...g,
        lease_owner: "",
        lease_epoch: 0,
        lease_expires_at: 0,
      }),
      drained_cleanly' = if (was_draining) drained_cleanly.union(Set(prev_owner)) else drained_cleanly,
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
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Eligible worker atomically claims a lease with a fresh monotonic lease_epoch.
  // Preserves generation queued_at across reclaim/retry.
  action claim_lease(wid: str): bool = {
    val g = generations.get(current_gen)
    val w = workers.get(wid)
    val epoch = next_lease_epoch
    val prev_owner = g.lease_owner
    val prev_was_draining = (prev_owner != "" and prev_owner != wid and workers.get(prev_owner).availability == "draining")
    val ws_cleared = if (prev_owner != "" and prev_owner != wid) {
      val pw = workers.get(prev_owner)
      val next_pw_avail = if (pw.availability == "draining") "paused" else pw.availability
      workers.put(prev_owner, { ...pw, active_lease_epoch: 0, availability: next_pw_avail })
    } else {
      workers
    }
    all {
      current_gen >= 1,
      worker_eligible_for_gen(workers, wid, g, server_clock),
      workers' = ws_cleared.put(wid, { ...w, active_lease_epoch: epoch }),
      generations' = generations.put(current_gen, {
        ...g,
        lease_owner: wid,
        lease_epoch: epoch,
        lease_expires_at: server_clock + LEASE_TTL,
      }),
      next_lease_epoch' = epoch + 1,
      max_epoch_seen' = epoch,
      claim_history' = claim_history.union(Set({
        gen_id: current_gen,
        claimed_by: wid,
        claimed_at: server_clock,
        queued_at: g.queued_at,
        higher_tier_active_fresh_at_claim: higher_tier_active_and_fresh(workers, wid, server_clock),
      })),
      drained_cleanly' = if (prev_was_draining) drained_cleanly.union(Set(prev_owner)) else drained_cleanly,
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
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Current lease holder submits a terminal test verdict ("success" or "failure").
  // Atomically commits verdict + pending publish intent; transitions draining -> paused.
  action submit_test_verdict(wid: str, outcome: str): bool = {
    val g = generations.get(current_gen)
    val w = workers.get(wid)
    val was_draining = w.availability == "draining"
    val next_avail = if (was_draining) "paused" else w.availability
    all {
      current_gen >= 1,
      (outcome == "success" or outcome == "failure"),
      g.verdict == "none",
      g.lease_owner == wid,
      g.lease_epoch == w.active_lease_epoch,
      g.lease_epoch > 0,
      server_clock < g.lease_expires_at,
      workers' = workers.put(wid, {
        ...w,
        active_lease_epoch: 0,
        availability: next_avail,
      }),
      generations' = generations.put(current_gen, {
        ...g,
        verdict: outcome,
        lease_owner: "",
        lease_epoch: 0,
        lease_expires_at: 0,
        outbox_status: "pending",
      }),
      drained_cleanly' = if (was_draining) drained_cleanly.union(Set(wid)) else drained_cleanly,
      verdict_commits' = verdict_commits.union(Set({
        gen_id: current_gen,
        epoch: w.active_lease_epoch,
        worker: wid,
        verdict: outcome,
        expected_epoch: g.lease_epoch,
        expected_worker: g.lease_owner,
        lease_unexpired: server_clock < g.lease_expires_at,
        prior_verdict: g.verdict,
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
      pause_history' = pause_history,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Current lease holder reports a recoverable infrastructure failure.
  // Retries up to MAX_INFRA_RETRIES; exhaustion commits terminal "infra_error" + pending outbox.
  action submit_infra_failure(wid: str): bool = {
    val g = generations.get(current_gen)
    val w = workers.get(wid)
    val was_draining = w.availability == "draining"
    val next_avail = if (was_draining) "paused" else w.availability
    val exhausted = g.infra_retries >= MAX_INFRA_RETRIES
    all {
      current_gen >= 1,
      g.verdict == "none",
      g.lease_owner == wid,
      g.lease_epoch == w.active_lease_epoch,
      g.lease_epoch > 0,
      server_clock < g.lease_expires_at,
      workers' = workers.put(wid, {
        ...w,
        active_lease_epoch: 0,
        availability: next_avail,
      }),
      generations' = generations.put(current_gen, {
        ...g,
        infra_retries: if (exhausted) g.infra_retries else g.infra_retries + 1,
        infra_exhausted: exhausted,
        verdict: if (exhausted) "infra_error" else "none",
        outbox_status: if (exhausted) "pending" else g.outbox_status,
        lease_owner: "",
        lease_epoch: 0,
        lease_expires_at: 0,
      }),
      drained_cleanly' = if (was_draining) drained_cleanly.union(Set(wid)) else drained_cleanly,
      verdict_commits' = if (exhausted) {
        verdict_commits.union(Set({
          gen_id: current_gen,
          epoch: w.active_lease_epoch,
          worker: wid,
          verdict: "infra_error",
          expected_epoch: g.lease_epoch,
          expected_worker: g.lease_owner,
          lease_unexpired: server_clock < g.lease_expires_at,
          prior_verdict: g.verdict,
        }))
      } else {
        verdict_commits
      },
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
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Guarded stale-epoch rejection (HTTP 409): a worker presenting an expired or superseded
  // lease epoch is fenced and cannot mutate verdicts or publish intents.
  action reject_stale_submission(wid: str, stale_epoch: int): bool = {
    val g = generations.get(current_gen)
    all {
      current_gen >= 1,
      ALL_WORKERS.contains(wid),
      stale_epoch >= 1,
      stale_epoch <= max_epoch_seen,
      (g.lease_owner != wid
        or g.lease_epoch != stale_epoch
        or server_clock >= g.lease_expires_at
        or g.verdict != "none"),
      stale_rejections' = stale_rejections + 1,
      server_clock' = server_clock,
      workers' = workers,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      generations' = generations,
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
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Broker transitions GitHub check gate to "pending" when a same-SHA rerequest starts
  // after a prior generation already published "success".
  action broker_publish_rerequest_pending: bool = {
    val g = generations.get(current_gen)
    all {
      current_gen >= 2,
      g.verdict == "none",
      not(rerequest_pending_sent),
      not(any_prior_gen_uncertain(generations, current_gen)),
      gh_gate_status' = "pending",
      rerequest_pending_sent' = true,
      server_clock' = server_clock,
      workers' = workers,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      generations' = generations,
      next_lease_epoch' = next_lease_epoch,
      max_epoch_seen' = max_epoch_seen,
      gh_runs_by_ext_id' = gh_runs_by_ext_id,
      gh_create_counts' = gh_create_counts,
      gh_publish_order' = gh_publish_order,
      gh_published_gen' = gh_published_gen,
      claim_history' = claim_history,
      pause_history' = pause_history,
      drained_cleanly' = drained_cleanly,
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Broker publishes a pending Check Run cleanly and records the GitHub Check Run correlation.
  action broker_publish_ok(gen: int): bool = {
    val g = generations.get(gen)
    val prev_creates = if (gh_create_counts.keys().contains(g.external_id)) gh_create_counts.get(g.external_id) else 0
    all {
      generations.keys().contains(gen),
      g.outbox_status == "pending",
      not(any_prior_gen_unpublished(generations, gen)),
      not(gh_runs_by_ext_id.keys().contains(g.external_id)),
      generations' = generations.put(gen, { ...g, outbox_status: "published" }),
      gh_runs_by_ext_id' = gh_runs_by_ext_id.put(g.external_id, g.verdict),
      gh_create_counts' = gh_create_counts.put(g.external_id, prev_creates + 1),
      gh_publish_order' = gh_publish_order.append(gen),
      gh_published_gen' = if (gen > gh_published_gen) gen else gh_published_gen,
      gh_gate_status' = if (gen >= gh_published_gen and gen == current_gen) g.verdict else gh_gate_status,
      server_clock' = server_clock,
      workers' = workers,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      next_lease_epoch' = next_lease_epoch,
      max_epoch_seen' = max_epoch_seen,
      rerequest_pending_sent' = rerequest_pending_sent,
      claim_history' = claim_history,
      pause_history' = pause_history,
      drained_cleanly' = drained_cleanly,
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
      uncertain_reconciled_count' = uncertain_reconciled_count,
    }
  }

  // Broker sends a create request whose response is lost after GitHub accepted the write.
  // Intent transitions to "uncertain" and blocks newer generations until reconciled by external_id.
  action broker_publish_uncertain(gen: int): bool = broker_reserve_uncertain(gen, true)

  action broker_claim_without_result(gen: int): bool = broker_reserve_uncertain(gen, false)

  action broker_reserve_uncertain(gen: int, created: bool): bool = {
    val g = generations.get(gen)
    val prev_creates = if (gh_create_counts.keys().contains(g.external_id)) gh_create_counts.get(g.external_id) else 0
    all {
      generations.keys().contains(gen),
      g.outbox_status == "pending",
      not(any_prior_gen_unpublished(generations, gen)),
      not(gh_runs_by_ext_id.keys().contains(g.external_id)),
      generations' = generations.put(gen, { ...g, outbox_status: "uncertain" }),
      gh_runs_by_ext_id' = if (created) gh_runs_by_ext_id.put(g.external_id, g.verdict) else gh_runs_by_ext_id,
      gh_create_counts' = if (created) gh_create_counts.put(g.external_id, prev_creates + 1) else gh_create_counts,
      gh_publish_order' = gh_publish_order,
      server_clock' = server_clock,
      workers' = workers,
      push_delivered' = push_delivered,
      pr_delivered' = pr_delivered,
      ready_for_review_delivered' = ready_for_review_delivered,
      rerequest_count' = rerequest_count,
      current_gen' = current_gen,
      next_lease_epoch' = next_lease_epoch,
      max_epoch_seen' = max_epoch_seen,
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

  // A listing miss cannot distinguish an unsent request from a write not yet observable.
  // Broker reconciles an uncertain create by querying GitHub with external_id.
  // Recovers the existing Check Run without creating a duplicate.
  action broker_reconcile_uncertain(gen: int): bool = {
    val g = generations.get(gen)
    val already_exists = gh_runs_by_ext_id.keys().contains(g.external_id)
    all {
      generations.keys().contains(gen),
      g.outbox_status == "uncertain",
      generations' = generations.put(gen, {
        ...g,
        outbox_status: if (already_exists) "published" else "uncertain",
      }),
      gh_publish_order' = if (already_exists) gh_publish_order.append(gen) else gh_publish_order,
      gh_published_gen' = if (already_exists and gen > gh_published_gen) gen else gh_published_gen,
      gh_gate_status' = if (already_exists and gen >= gh_published_gen and gen == current_gen) g.verdict else gh_gate_status,
      uncertain_reconciled_count' = uncertain_reconciled_count + 1,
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
      rerequest_pending_sent' = rerequest_pending_sent,
      claim_history' = claim_history,
      pause_history' = pause_history,
      drained_cleanly' = drained_cleanly,
      verdict_commits' = verdict_commits,
      stale_rejections' = stale_rejections,
    }
  }

  action stutter: bool = all {
    server_clock' = server_clock,
    workers' = workers,
    push_delivered' = push_delivered,
    pr_delivered' = pr_delivered,
    ready_for_review_delivered' = ready_for_review_delivered,
    rerequest_count' = rerequest_count,
    current_gen' = current_gen,
    generations' = generations,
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

  action step: bool = {
    nondet wid = oneOf(ALL_WORKERS)
    nondet outcome = oneOf(Set("success", "failure"))
    nondet gen = oneOf(Set(1, 2))
    nondet stale_ep = oneOf(Set(1, 2, 3))
    any {
      tick_clock,
      heartbeat(wid),
      admit_push,
      admit_pr,
      deliver_ready_for_review,
      admit_rerequest,
      pause_worker(wid),
      resume_worker(wid),
      expire_lease,
      claim_lease(wid),
      submit_test_verdict(wid, outcome),
      submit_infra_failure(wid),
      reject_stale_submission(wid, stale_ep),
      broker_publish_rerequest_pending,
      broker_publish_ok(gen),
      broker_publish_uncertain(gen),
      broker_claim_without_result(gen),
      broker_reconcile_uncertain(gen),
      stutter,
    }
  }

  // --- Core safety invariants (Model 0028) ---

  // I1: Duplicate push + PR delivery never creates >1 initial generation without an explicit rerequest.
  val inv_dedup_single_initial_gen: bool =
    (rerequest_count == 0) implies (current_gen <= 1 and generations.keys().size() <= 1)

  // I2: Tier-2 worker never claims before grace window while Tier-1 is active and fresh.
  val inv_priority_grace_respected: bool =
    claim_history.forall(c =>
      c.higher_tier_active_fresh_at_claim implies (c.claimed_at >= c.queued_at + GRACE_WINDOW)
    )

  // I3: Pausing a worker with a live lease drains it and never aborts the active lease.
  val inv_pause_drain_preserves_live_lease: bool =
    ALL_WORKERS.forall(wid => {
      val w = workers.get(wid)
      (w.availability == "paused" implies w.active_lease_epoch == 0)
      and (w.availability == "paused" implies not(
        generations.keys().exists(k => generations.get(k).lease_owner == wid)
      ))
    })
    and pause_history.forall(p =>
      p.had_live_lease implies (
        p.next_availability == "draining"
        and p.lease_epoch_after == p.lease_epoch_before
        and p.lease_epoch_after > 0
      )
    )

  // I4: Stale/expired lease holders are fenced, committed verdicts never mutate, and lease_epoch is strictly monotonic.
  val inv_stale_epoch_fenced: bool =
    next_lease_epoch == max_epoch_seen + 1
    and verdict_commits.forall(vc =>
      vc.epoch > 0
      and vc.epoch == vc.expected_epoch
      and vc.worker == vc.expected_worker
      and vc.lease_unexpired
      and vc.prior_verdict == "none"
      and generations.keys().contains(vc.gen_id)
      and generations.get(vc.gen_id).verdict == vc.verdict
    )

  // I5: Broker never creates duplicate Check Runs for the same external_id or publishes out of order.
  val inv_uncertain_create_reconciled: bool =
    gh_create_counts.keys().forall(ext_id => gh_create_counts.get(ext_id) <= 1)
    and gh_publish_order.indices().forall(i =>
      gh_publish_order.indices().forall(j =>
        (i < j) implies (gh_publish_order[i] < gh_publish_order[j])
      )
    )

  // I6: Bounded infra retry exhaustion never exceeds MAX_INFRA_RETRIES and never produces a passing check.
  val inv_infra_exhaustion_never_passes: bool =
    generations.keys().forall(k => {
      val g = generations.get(k)
      g.infra_retries <= MAX_INFRA_RETRIES
      and (g.infra_exhausted implies g.verdict == "infra_error")
    })

  // I7: Same-SHA rerequest pending gate transition never leaves stale green visible while gen >= 2 is running.
  val inv_rerequest_pending_blocks_stale_green: bool =
    (current_gen >= 2 and rerequest_pending_sent and generations.get(current_gen).verdict == "none")
      implies (gh_gate_status == "pending")

  val all_invariants: bool = all {
    inv_dedup_single_initial_gen,
    inv_priority_grace_respected,
    inv_pause_drain_preserves_live_lease,
    inv_stale_epoch_fenced,
    inv_uncertain_create_reconciled,
    inv_infra_exhaustion_never_passes,
    inv_rerequest_pending_blocks_stale_green,
  }
}
