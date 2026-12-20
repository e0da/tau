// -*- mode: Bluespec; -*-
// Seeded-defect and 3-part fault-containment proofs for Model 0021.
//
// Each of the 6 registered failure modes exposes:
//   1. `step_defect_<id>`    (unguarded fault -> breaks `broken_invariant`)
//   2. `step_mitigated_<id>` (same fault active + routing guard -> preserves `broken_invariant`)
//   3. `inv_progress_<id>`   (negated progress witness -> violated under `step_mitigated_<id>`,
//                             proving the guarded system still reaches useful progress)

module capability_lifecycle_defects {
  import capability_lifecycle.* from "./capability_lifecycle"

  // --- 1. claimant_crash ---
  // Unguarded: tick advances past lease_until without expiring crashed claimant's lease.
  action tick_no_lease_expiry: bool = all {
    now_tick < MAX_TICK,
    now_tick' = now_tick + 1,
    next_version' = next_version,
    requests' = requests,
    clusters' = clusters,
    overlay_pin' = overlay_pin,
    bus_queue' = bus_queue,
    obs_rank' = obs_rank,
    invocations' = invocations,
    crashed_builders' = crashed_builders,
    notify_regressed' = notify_regressed,
    bus_dropped_count' = bus_dropped_count,
    rework_count' = rework_count,
    recovered_released_via_poll' = recovered_released_via_poll,
  }

  action step_defect_claimant_crash = any {
    nondet r = REQ_IDS.oneOf()
    nondet s = SESSIONS.oneOf()
    submit_request(r, s),

    nondet r = REQ_IDS.oneOf()
    nondet c = CLUSTERS.oneOf()
    triage_accept(r, c),

    nondet c = CLUSTERS.oneOf()
    nondet b = BUILDERS.oneOf()
    claim_cluster(c, b),

    nondet b = BUILDERS.oneOf()
    builder_crash(b),

    tick_no_lease_expiry,
  }

  action step_mitigated_claimant_crash = step

  val inv_progress_claimant_crash: bool =
    not(CLUSTERS.exists(c => clusters.get(c).expired_after_crash and clusters.get(c).stage == "released"))

  // --- 2. duplicate_requests ---
  // Unguarded: dedup marks request deduped without transferring subscribers to target cluster.
  action triage_dedup_no_transfer(r: str, c: str): bool = {
    val req = requests.get(r)
    val cl = clusters.get(c)
    all {
      req.status == "requested",
      cl.triaged_accepted,
      not(req.subscribers.subseteq(cl.subscribers)),
      requests' = requests.set(r, { ...req, status: "deduped", cluster: c }),
      now_tick' = now_tick,
      next_version' = next_version,
      clusters' = clusters,
      overlay_pin' = overlay_pin,
      bus_queue' = bus_queue,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action step_defect_duplicate_requests = any {
    nondet r = REQ_IDS.oneOf()
    nondet s = SESSIONS.oneOf()
    submit_request(r, s),

    nondet r = REQ_IDS.oneOf()
    nondet c = CLUSTERS.oneOf()
    triage_accept(r, c),

    nondet r = REQ_IDS.oneOf()
    nondet c = CLUSTERS.oneOf()
    triage_dedup_no_transfer(r, c),
  }

  action step_mitigated_duplicate_requests = step

  val inv_progress_duplicate_requests: bool =
    not(
      REQ_IDS.exists(r => requests.get(r).status == "deduped") and
      CLUSTERS.exists(c => clusters.get(c).stage == "released" and clusters.get(c).subscribers.size() >= 2)
    )

  // --- 3. bus_loss_and_reorder ---
  // Unguarded: consumer overwrites observed rank with stale/reordered bus message.
  action bus_deliver_unfiltered(s: str, msg: BusMsg): bool = {
    val cl = clusters.get(msg.cluster)
    val cur = obs_rank.get(s).get(msg.cluster)
    all {
      bus_queue.contains(msg),
      cl.subscribers.contains(s),
      obs_rank' = obs_rank.set(s, obs_rank.get(s).set(msg.cluster, msg.rank)),
      notify_regressed' = (notify_regressed or (msg.rank < cur)),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      clusters' = clusters,
      overlay_pin' = overlay_pin,
      bus_queue' = bus_queue,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action step_defect_bus_loss_and_reorder = any {
    step,
    nondet s = SESSIONS.oneOf()
    nondet msg = bus_queue.oneOf()
    bus_deliver_unfiltered(s, msg),
  }

  action step_mitigated_bus_loss_and_reorder = step

  val inv_progress_bus_loss_and_reorder: bool =
    not(recovered_released_via_poll)

  // --- 4. review_rejection ---
  // Unguarded: invokes a capability that was rejected (closed_unmerged or changes_requested).
  action invoke_rejected(o: str, c: str): bool = {
    val cl = clusters.get(c)
    val pin = overlay_pin.get(o)
    all {
      cl.stage == "closed_unmerged" or cl.stage == "changes_requested",
      invocations' = invocations.union(Set({
        overlay: o,
        cluster: c,
        version: 1,
        stage_at_invoke: cl.stage,
        pin_at_invoke: pin
      })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      clusters' = clusters,
      overlay_pin' = overlay_pin,
      bus_queue' = bus_queue,
      obs_rank' = obs_rank,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action step_defect_review_rejection = any {
    step,
    nondet o = OVERLAYS.oneOf()
    nondet c = CLUSTERS.oneOf()
    invoke_rejected(o, c),
  }

  action step_mitigated_review_rejection = step

  val inv_progress_review_rejection: bool =
    not(CLUSTERS.exists(c => clusters.get(c).had_changes_requested and clusters.get(c).stage == "released"))

  // --- 5. overlay_pin_lag ---
  // Unguarded: overlay invokes a released capability without checking overlay_pin[o].
  action invoke_ignoring_pin(o: str, c: str): bool = {
    val cl = clusters.get(c)
    val pin = overlay_pin.get(o)
    all {
      cl.stage == "released",
      cl.release_version > pin,
      invocations' = invocations.union(Set({
        overlay: o,
        cluster: c,
        version: cl.release_version,
        stage_at_invoke: cl.stage,
        pin_at_invoke: pin
      })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      clusters' = clusters,
      overlay_pin' = overlay_pin,
      bus_queue' = bus_queue,
      obs_rank' = obs_rank,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action step_defect_overlay_pin_lag = any {
    step,
    nondet o = OVERLAYS.oneOf()
    nondet c = CLUSTERS.oneOf()
    invoke_ignoring_pin(o, c),
  }

  action step_mitigated_overlay_pin_lag = step

  val inv_progress_overlay_pin_lag: bool =
    not(
      invocations.exists(inv =>
        inv.overlay == "overlay_a" and
        inv.version > 0 and
        OVERLAYS.exists(other => other != inv.overlay and overlay_pin.get(other) < inv.version)
      )
    )

  // --- 6. revert_after_release ---
  // Unguarded: overlay invokes a capability after it has been revoked.
  action invoke_revoked(o: str, c: str): bool = {
    val cl = clusters.get(c)
    val pin = overlay_pin.get(o)
    all {
      cl.stage == "revoked",
      invocations' = invocations.union(Set({
        overlay: o,
        cluster: c,
        version: cl.release_version,
        stage_at_invoke: cl.stage,
        pin_at_invoke: pin
      })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      clusters' = clusters,
      overlay_pin' = overlay_pin,
      bus_queue' = bus_queue,
      obs_rank' = obs_rank,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action step_defect_revert_after_release = any {
    step,
    nondet o = OVERLAYS.oneOf()
    nondet c = CLUSTERS.oneOf()
    invoke_revoked(o, c),
  }

  action step_mitigated_revert_after_release = step

  val inv_progress_revert_after_release: bool =
    not(
      CLUSTERS.exists(c =>
        clusters.get(c).stage == "revoked" and
        SESSIONS.exists(s => obs_rank.get(s).get(c) == stage_rank("revoked"))
      )
    )
}
