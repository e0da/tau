// -*- mode: Bluespec; -*-
// Model 0021: Capability Lifecycle & Fault Containment.
//
// Models async pubsub capability requests, triage/clustering (declined,
// deduped with subscriber transfer, accepted), lease-backed builder claims
// with expiry/reclaim, full-fidelity release pipeline (built -> ci_verified ->
// reviewed -> changes_requested / closed_unmerged / merged -> released ->
// revoked, plus abandoned), per-overlay pin adoption, and lossy/reordered bus
// notifications backed by canonical state queries.

module capability_lifecycle {
  pure val REQ_IDS: Set[str] = Set("r1", "r2")
  pure val CLUSTERS: Set[str] = Set("c1", "c2")
  pure val SESSIONS: Set[str] = Set("s1", "s2")
  pure val BUILDERS: Set[str] = Set("b1", "b2")
  pure val OVERLAYS: Set[str] = Set("overlay_a", "overlay_b")

  pure val LEASE_TTL: int = 2
  pure val MAX_TICK: int = 12

  pure val BUILD_OR_LATER_STAGES: Set[str] = Set(
    "claimed",
    "built",
    "ci_verified",
    "reviewed",
    "changes_requested",
    "closed_unmerged",
    "merged",
    "released",
    "revoked"
  )

  pure def stage_rank(st: str): int = {
    if (st == "uncreated") 0
    else if (st == "accepted") 1
    else if (st == "claimed") 2
    else if (st == "built") 3
    else if (st == "ci_verified") 4
    else if (st == "reviewed" or st == "changes_requested") 5
    else if (st == "closed_unmerged" or st == "abandoned" or st == "merged") 6
    else if (st == "released") 7
    else if (st == "revoked") 8
    else 0
  }

  type ReqState = {
    status: str,
    subscribers: Set[str],
    cluster: str,
    decline_reason: str
  }

  type ClusterState = {
    stage: str,
    triaged_accepted: bool,
    active_claimants: Set[str],
    lease_until: int,
    subscribers: Set[str],
    release_version: int,
    expired_after_crash: bool,
    had_changes_requested: bool
  }

  type BusMsg = {
    cluster: str,
    rank: int,
    stage: str
  }

  type Invocation = {
    overlay: str,
    cluster: str,
    version: int,
    stage_at_invoke: str,
    pin_at_invoke: int
  }

  var now_tick: int
  var next_version: int
  var requests: str -> ReqState
  var clusters: str -> ClusterState
  var overlay_pin: str -> int
  var bus_queue: Set[BusMsg]
  var obs_rank: str -> (str -> int)
  var invocations: Set[Invocation]
  var crashed_builders: Set[str]
  var notify_regressed: bool
  var bus_dropped_count: int
  var rework_count: int
  var recovered_released_via_poll: bool

  pure val EMPTY_REQ: ReqState = {
    status: "unsubmitted",
    subscribers: Set(),
    cluster: "",
    decline_reason: ""
  }

  pure val EMPTY_CLUSTER: ClusterState = {
    stage: "uncreated",
    triaged_accepted: false,
    active_claimants: Set(),
    lease_until: 0,
    subscribers: Set(),
    release_version: 0,
    expired_after_crash: false,
    had_changes_requested: false
  }

  action init = all {
    now_tick' = 0,
    next_version' = 1,
    requests' = REQ_IDS.mapBy(_ => EMPTY_REQ),
    clusters' = CLUSTERS.mapBy(_ => EMPTY_CLUSTER),
    overlay_pin' = OVERLAYS.mapBy(_ => 0),
    bus_queue' = Set(),
    obs_rank' = SESSIONS.mapBy(_ => CLUSTERS.mapBy(_ => 0)),
    invocations' = Set(),
    crashed_builders' = Set(),
    notify_regressed' = false,
    bus_dropped_count' = 0,
    rework_count' = 0,
    recovered_released_via_poll' = false,
  }

  action submit_request(r: str, s: str): bool = {
    val req = requests.get(r)
    all {
      req.status == "unsubmitted",
      requests' = requests.set(r, {
        status: "requested",
        subscribers: Set(s),
        cluster: "",
        decline_reason: ""
      }),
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

  action triage_decline(r: str): bool = {
    val req = requests.get(r)
    all {
      req.status == "requested",
      requests' = requests.set(r, {
        ...req,
        status: "declined",
        decline_reason: "out_of_scope"
      }),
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

  action triage_accept(r: str, c: str): bool = {
    val req = requests.get(r)
    val cl = clusters.get(c)
    all {
      req.status == "requested",
      cl.stage == "uncreated",
      requests' = requests.set(r, { ...req, status: "accepted", cluster: c }),
      clusters' = clusters.set(c, {
        stage: "accepted",
        triaged_accepted: true,
        active_claimants: Set(),
        lease_until: 0,
        subscribers: req.subscribers,
        release_version: 0,
        expired_after_crash: false,
        had_changes_requested: false
      }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("accepted"), stage: "accepted" })),
      now_tick' = now_tick,
      next_version' = next_version,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action triage_dedup(r: str, c: str): bool = {
    val req = requests.get(r)
    val cl = clusters.get(c)
    all {
      req.status == "requested",
      cl.triaged_accepted,
      requests' = requests.set(r, { ...req, status: "deduped", cluster: c }),
      clusters' = clusters.set(c, {
        ...cl,
        subscribers: cl.subscribers.union(req.subscribers)
      }),
      now_tick' = now_tick,
      next_version' = next_version,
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

  action claim_cluster(c: str, b: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "accepted",
      cl.triaged_accepted,
      cl.active_claimants.size() == 0,
      not(crashed_builders.contains(b)),
      clusters' = clusters.set(c, {
        ...cl,
        stage: "claimed",
        active_claimants: Set(b),
        lease_until: now_tick + LEASE_TTL
      }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("claimed"), stage: "claimed" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action abandon_cluster(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "accepted",
      clusters' = clusters.set(c, {
        ...cl,
        stage: "abandoned",
        active_claimants: Set(),
        lease_until: 0
      }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("abandoned"), stage: "abandoned" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action builder_crash(b: str): bool = all {
    not(crashed_builders.contains(b)),
    crashed_builders' = crashed_builders.union(Set(b)),
    now_tick' = now_tick,
    next_version' = next_version,
    requests' = requests,
    clusters' = clusters,
    overlay_pin' = overlay_pin,
    bus_queue' = bus_queue,
    obs_rank' = obs_rank,
    invocations' = invocations,
    notify_regressed' = notify_regressed,
    bus_dropped_count' = bus_dropped_count,
    rework_count' = rework_count,
    recovered_released_via_poll' = recovered_released_via_poll,
  }

  action tick: bool = {
    val next_t = now_tick + 1
    all {
      now_tick < MAX_TICK,
      now_tick' = next_t,
      clusters' = CLUSTERS.mapBy(c => {
        val cl = clusters.get(c)
        if (cl.stage == "claimed" and next_t >= cl.lease_until) {
          val crashed_claimant = cl.active_claimants.exists(b => crashed_builders.contains(b))
          {
            ...cl,
            stage: "accepted",
            active_claimants: Set(),
            lease_until: 0,
            expired_after_crash: cl.expired_after_crash or crashed_claimant
          }
        } else {
          cl
        }
      }),
      next_version' = next_version,
      requests' = requests,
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

  action build_capability(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "claimed",
      cl.active_claimants.exists(b => not(crashed_builders.contains(b))),
      now_tick < cl.lease_until,
      clusters' = clusters.set(c, {
        ...cl,
        stage: "built",
        active_claimants: Set(),
        lease_until: 0
      }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("built"), stage: "built" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action ci_verify(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "built",
      clusters' = clusters.set(c, { ...cl, stage: "ci_verified" }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("ci_verified"), stage: "ci_verified" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action review_approve(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "ci_verified",
      clusters' = clusters.set(c, { ...cl, stage: "reviewed" }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("reviewed"), stage: "reviewed" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action review_request_changes(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "ci_verified",
      clusters' = clusters.set(c, { ...cl, stage: "changes_requested", had_changes_requested: true }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("changes_requested"), stage: "changes_requested" })),
      rework_count' = rework_count + 1,
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action rework_rebuild(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "changes_requested",
      clusters' = clusters.set(c, { ...cl, stage: "built" }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("built"), stage: "built" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action review_close_unmerged(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "ci_verified" or cl.stage == "changes_requested",
      clusters' = clusters.set(c, { ...cl, stage: "closed_unmerged" }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("closed_unmerged"), stage: "closed_unmerged" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action merge_capability(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "reviewed",
      clusters' = clusters.set(c, { ...cl, stage: "merged" }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("merged"), stage: "merged" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action release_capability(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "merged",
      clusters' = clusters.set(c, {
        ...cl,
        stage: "released",
        release_version: next_version
      }),
      next_version' = next_version + 1,
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("released"), stage: "released" })),
      now_tick' = now_tick,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action revoke_capability(c: str): bool = {
    val cl = clusters.get(c)
    all {
      cl.stage == "released",
      clusters' = clusters.set(c, { ...cl, stage: "revoked" }),
      bus_queue' = bus_queue.union(Set({ cluster: c, rank: stage_rank("revoked"), stage: "revoked" })),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      overlay_pin' = overlay_pin,
      obs_rank' = obs_rank,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action advance_overlay_pin(o: str): bool = all {
    overlay_pin.get(o) < next_version - 1,
    overlay_pin' = overlay_pin.set(o, overlay_pin.get(o) + 1),
    now_tick' = now_tick,
    next_version' = next_version,
    requests' = requests,
    clusters' = clusters,
    bus_queue' = bus_queue,
    obs_rank' = obs_rank,
    invocations' = invocations,
    crashed_builders' = crashed_builders,
    notify_regressed' = notify_regressed,
    bus_dropped_count' = bus_dropped_count,
    rework_count' = rework_count,
    recovered_released_via_poll' = recovered_released_via_poll,
  }

  action invoke_capability(o: str, c: str): bool = {
    val cl = clusters.get(c)
    val pin = overlay_pin.get(o)
    all {
      cl.stage == "released",
      cl.release_version > 0,
      cl.release_version <= pin,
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

  action bus_drop(msg: BusMsg): bool = all {
    bus_queue.contains(msg),
    bus_queue' = bus_queue.exclude(Set(msg)),
    bus_dropped_count' = bus_dropped_count + 1,
    now_tick' = now_tick,
    next_version' = next_version,
    requests' = requests,
    clusters' = clusters,
    overlay_pin' = overlay_pin,
    obs_rank' = obs_rank,
    invocations' = invocations,
    crashed_builders' = crashed_builders,
    notify_regressed' = notify_regressed,
    rework_count' = rework_count,
    recovered_released_via_poll' = recovered_released_via_poll,
  }

  action bus_deliver(s: str, msg: BusMsg): bool = {
    val cl = clusters.get(msg.cluster)
    val cur = obs_rank.get(s).get(msg.cluster)
    val updated = if (msg.rank > cur) msg.rank else cur
    all {
      bus_queue.contains(msg),
      cl.subscribers.contains(s),
      obs_rank' = obs_rank.set(s, obs_rank.get(s).set(msg.cluster, updated)),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      clusters' = clusters,
      overlay_pin' = overlay_pin,
      bus_queue' = bus_queue,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
      recovered_released_via_poll' = recovered_released_via_poll,
    }
  }

  action poll_canonical_state(s: str, c: str): bool = {
    val cl = clusters.get(c)
    val cur = obs_rank.get(s).get(c)
    val canonical = stage_rank(cl.stage)
    val updated = if (canonical > cur) canonical else cur
    val recovered_now =
      canonical >= stage_rank("released") and
      cur < stage_rank("released") and
      not(bus_queue.contains({ cluster: c, rank: stage_rank("released"), stage: "released" }))
    all {
      cl.subscribers.contains(s),
      obs_rank' = obs_rank.set(s, obs_rank.get(s).set(c, updated)),
      recovered_released_via_poll' = (recovered_released_via_poll or recovered_now),
      now_tick' = now_tick,
      next_version' = next_version,
      requests' = requests,
      clusters' = clusters,
      overlay_pin' = overlay_pin,
      bus_queue' = bus_queue,
      invocations' = invocations,
      crashed_builders' = crashed_builders,
      notify_regressed' = notify_regressed,
      bus_dropped_count' = bus_dropped_count,
      rework_count' = rework_count,
    }
  }

  action step = any {
    nondet r = REQ_IDS.oneOf()
    nondet s = SESSIONS.oneOf()
    submit_request(r, s),

    nondet r = REQ_IDS.oneOf()
    triage_decline(r),

    nondet r = REQ_IDS.oneOf()
    nondet c = CLUSTERS.oneOf()
    triage_accept(r, c),

    nondet r = REQ_IDS.oneOf()
    nondet c = CLUSTERS.oneOf()
    triage_dedup(r, c),

    nondet c = CLUSTERS.oneOf()
    nondet b = BUILDERS.oneOf()
    claim_cluster(c, b),

    nondet c = CLUSTERS.oneOf()
    abandon_cluster(c),

    nondet b = BUILDERS.oneOf()
    builder_crash(b),

    tick,

    nondet c = CLUSTERS.oneOf()
    build_capability(c),

    nondet c = CLUSTERS.oneOf()
    ci_verify(c),

    nondet c = CLUSTERS.oneOf()
    review_approve(c),

    nondet c = CLUSTERS.oneOf()
    review_request_changes(c),

    nondet c = CLUSTERS.oneOf()
    rework_rebuild(c),

    nondet c = CLUSTERS.oneOf()
    review_close_unmerged(c),

    nondet c = CLUSTERS.oneOf()
    merge_capability(c),

    nondet c = CLUSTERS.oneOf()
    release_capability(c),

    nondet c = CLUSTERS.oneOf()
    revoke_capability(c),

    nondet o = OVERLAYS.oneOf()
    advance_overlay_pin(o),

    nondet o = OVERLAYS.oneOf()
    nondet c = CLUSTERS.oneOf()
    invoke_capability(o, c),

    nondet msg = bus_queue.oneOf()
    bus_drop(msg),

    nondet s = SESSIONS.oneOf()
    nondet msg = bus_queue.oneOf()
    bus_deliver(s, msg),

    nondet s = SESSIONS.oneOf()
    nondet c = CLUSTERS.oneOf()
    poll_canonical_state(s, c),
  }

  // Invariant 1: No capability enters claimed/built/ci_verified/reviewed/merged/released
  // unless its cluster was accepted in triage.
  val inv_no_build_without_triage: bool =
    CLUSTERS.forall(c => {
      val cl = clusters.get(c)
      BUILD_OR_LATER_STAGES.contains(cl.stage) implies cl.triaged_accepted
    })

  // Invariant 2: At most one active (unexpired) claimant per cluster;
  // no zombie claim blocks progress after lease expiry.
  val inv_single_claimant: bool =
    CLUSTERS.forall(c => {
      val cl = clusters.get(c)
      cl.active_claimants.size() <= 1 and
      (cl.stage == "claimed" implies cl.active_claimants.size() == 1) and
      not(cl.stage == "claimed" and now_tick >= cl.lease_until)
    })

  // Invariant 3: Every recorded invocation by overlay O targets a version that was
  // released, <= overlay_pin[O], and not revoked (and never closed_unmerged or unreviewed).
  val inv_invoke_only_pinned_not_revoked: bool =
    invocations.forall(inv =>
      inv.stage_at_invoke == "released" and
      inv.version > 0 and
      inv.version <= inv.pin_at_invoke
    )

  // Invariant 4: Subscriber observed milestone rank never decreases, never observes
  // released before actual release, deduped subscribers are transferred to target cluster,
  // and declined requests carry a non-empty reason.
  val inv_notify_monotonic_and_honest: bool =
    not(notify_regressed) and
    SESSIONS.forall(s =>
      CLUSTERS.forall(c => {
        val cl = clusters.get(c)
        val observed = obs_rank.get(s).get(c)
        (observed >= stage_rank("released") implies (cl.stage == "released" or cl.stage == "revoked"))
      })
    ) and
    REQ_IDS.forall(r => {
      val req = requests.get(r)
      (req.status == "declined" implies req.decline_reason != "") and
      (req.status == "deduped" implies req.subscribers.subseteq(clusters.get(req.cluster).subscribers))
    })

  val inv_all: bool = all {
    inv_no_build_without_triage,
    inv_single_claimant,
    inv_invoke_only_pinned_not_revoked,
    inv_notify_monotonic_and_honest,
  }
}
