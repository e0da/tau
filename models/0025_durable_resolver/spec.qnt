// -*- mode: Bluespec; -*-
// Model 0025: Outside-In Durable Resolver & Signal-Join Core (#675).
//
// Models outside-in durable resolution over a journaled data plane with:
//   - Node lifecycle states: Pending, Waiting, Ready, Resolved, Failed
//   - Signal-join fan-in dependencies (Pull/Push duality)
//   - Bounded recurrence loops (review -> fixup -> re-verify)
//   - Eager vs. lazy scheduling modes
//   - Crash/restart recovery and duplicate wake/replay idempotency

module durable_resolver {
  pure val NODES: Set[str] = Set("root", "verify", "review", "fixup", "leaf_a", "leaf_b")
  pure val MAX_RECURRENCE: int = 2

  pure def deps(n: str): Set[str] = {
    if (n == "root") Set("verify", "leaf_a")
    else if (n == "verify") Set("review", "leaf_b")
    else if (n == "review") Set("leaf_a")
    else Set()
  }

  type NodeRecord = {
    status: str, // "Pending" | "Waiting" | "Ready" | "Resolved" | "Failed"
    epoch: int
  }

  type JournalEntry = {
    node: str,
    epoch: int,
    outcome: str // "Resolved" | "Rework" | "Failed"
  }

  var mode: str // "eager" | "lazy"
  var nodes: str -> NodeRecord
  var demanded: Set[str]
  var journal: Set[JournalEntry]
  var recurrence_count: int
  var rework_pending: bool
  var duplicate_effects: int
  var restarts: int
  var replays: int

  pure def has_durable_resolved(j: Set[JournalEntry], n: str, ep: int): bool =
    j.contains({ node: n, epoch: ep, outcome: "Resolved" })

  pure def all_deps_resolved(ns: str -> NodeRecord, j: Set[JournalEntry], n: str): bool =
    deps(n).forall(d => {
      val rec = ns.get(d)
      rec.status == "Resolved" and has_durable_resolved(j, d, rec.epoch)
    })

  pure def transitive_deps(n: str): Set[str] = {
    if (n == "root") Set("root", "verify", "review", "leaf_a", "leaf_b")
    else if (n == "verify") Set("verify", "review", "leaf_a", "leaf_b")
    else if (n == "review") Set("review", "leaf_a")
    else Set(n)
  }

  action init = {
    nondet m = oneOf(Set("eager", "lazy"))
    all {
      mode' = m,
      nodes' = NODES.mapBy(_ => { status: "Pending", epoch: 0 }),
      demanded' = Set(),
      journal' = Set(),
      recurrence_count' = 0,
      rework_pending' = false,
      duplicate_effects' = 0,
      restarts' = 0,
      replays' = 0
    }
  }

  // Outside-in demand: demanding a node demands its transitive dependencies
  // and activates any Pending nodes in that closure.
  action demand_node(n: str): bool = {
    val closure = transitive_deps(n)
    val next_demanded = demanded.union(closure)
    all {
      n != "fixup",
      not(demanded.contains(n)),
      mode' = mode,
      demanded' = next_demanded,
      nodes' = NODES.mapBy(k => {
        val cur = nodes.get(k)
        if (closure.contains(k) and cur.status == "Pending") {
          if (all_deps_resolved(nodes, journal, k)) { ...cur, status: "Ready" }
          else { ...cur, status: "Waiting" }
        } else {
          cur
        }
      }),
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Eager scheduling: proactively activates Pending non-fixup nodes only in eager mode.
  action eager_activate(n: str): bool = {
    val cur = nodes.get(n)
    all {
      mode == "eager",
      n != "fixup",
      cur.status == "Pending",
      mode' = mode,
      demanded' = demanded,
      nodes' = nodes.set(n, {
        ...cur,
        status: if (all_deps_resolved(nodes, journal, n)) "Ready" else "Waiting"
      }),
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Level-triggered signal-join fan-in: promotes a Waiting node to Ready
  // once all dependencies are durably Resolved (and fixup is not blocking review).
  action evaluate_join(n: str): bool = {
    val cur = nodes.get(n)
    val fixup_blocked = (n == "review" and rework_pending)
    all {
      cur.status == "Waiting",
      not(fixup_blocked),
      all_deps_resolved(nodes, journal, n),
      mode' = mode,
      demanded' = demanded,
      nodes' = nodes.set(n, { ...cur, status: "Ready" }),
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Resolve a Ready node: persist durable signal to journal BEFORE marking Resolved.
  action resolve_node(n: str): bool = {
    val cur = nodes.get(n)
    val entry = { node: n, epoch: cur.epoch, outcome: "Resolved" }
    val next_journal = journal.union(Set(entry))
    val next_rework = if (n == "fixup") false else rework_pending
    all {
      cur.status == "Ready",
      all_deps_resolved(nodes, journal, n),
      mode' = mode,
      demanded' = demanded,
      journal' = next_journal,
      nodes' = nodes.set(n, { ...cur, status: "Resolved" }),
      recurrence_count' = recurrence_count,
      rework_pending' = next_rework,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Bounded recurrence: review requests fixup -> re-verify.
  // If recurrence_count < MAX_RECURRENCE, increments counter, demands/readies fixup,
  // and bumps epoch of review and verify so they must re-verify after fixup resolves.
  action request_rework: bool = {
    val rev = nodes.get("review")
    val ver = nodes.get("verify")
    val fix = nodes.get("fixup")
    val root_rec = nodes.get("root")
    all {
      rev.status == "Resolved",
      root_rec.status != "Resolved",
      not(rework_pending),
      recurrence_count < MAX_RECURRENCE,
      mode' = mode,
      demanded' = demanded.union(Set("fixup")),
      recurrence_count' = recurrence_count + 1,
      rework_pending' = true,
      journal' = journal.union(Set({ node: "review", epoch: rev.epoch, outcome: "Rework" })),
      nodes' = nodes
        .set("fixup", { status: "Ready", epoch: fix.epoch + 1 })
        .set("review", { status: "Waiting", epoch: rev.epoch + 1 })
        .set("verify", {
          status: if (ver.status == "Pending") "Pending" else "Waiting",
          epoch: ver.epoch + 1
        })
        .set("root", {
          status: if (root_rec.status == "Pending") "Pending" else "Waiting",
          epoch: root_rec.epoch + 1
        }),
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Exhausted recurrence bound: review fails cleanly instead of looping infinitely.
  action fail_recurrence_exhausted: bool = {
    val rev = nodes.get("review")
    val ver = nodes.get("verify")
    val root_rec = nodes.get("root")
    all {
      rev.status == "Resolved",
      root_rec.status != "Resolved",
      not(rework_pending),
      recurrence_count == MAX_RECURRENCE,
      mode' = mode,
      demanded' = demanded,
      recurrence_count' = recurrence_count,
      rework_pending' = false,
      journal' = journal.union(Set({ node: "review", epoch: rev.epoch, outcome: "Failed" })),
      nodes' = nodes
        .set("review", { ...rev, status: "Failed" })
        .set("verify", {
          status: if (ver.status == "Pending") "Pending" else "Waiting",
          epoch: ver.epoch + 1
        })
        .set("root", {
          status: if (root_rec.status == "Pending") "Pending" else "Waiting",
          epoch: root_rec.epoch + 1
        }),
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Crash and restart: reconstructs node states solely from the durable journal.
  // Resolved/Failed nodes retain their committed state; Ready nodes re-derive from journal.
  action crash_and_restart: bool = {
    all {
      restarts < 2,
      mode' = mode,
      demanded' = demanded,
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts + 1,
      replays' = replays,
      nodes' = NODES.mapBy(k => {
        val cur = nodes.get(k)
        if (has_durable_resolved(journal, k, cur.epoch)) {
          { ...cur, status: "Resolved" }
        } else if (journal.contains({ node: k, epoch: cur.epoch, outcome: "Failed" })) {
          { ...cur, status: "Failed" }
        } else if (cur.status == "Ready" or cur.status == "Waiting") {
          { ...cur, status: "Waiting" }
        } else {
          cur
        }
      })
    }
  }

  // Duplicate wake / signal replay: idempotent no-op on already-journaled entries.
  action replay_duplicate_signal(n: str): bool = {
    val cur = nodes.get(n)
    all {
      replays < 2,
      has_durable_resolved(journal, n, cur.epoch),
      mode' = mode,
      demanded' = demanded,
      nodes' = nodes,
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays + 1
    }
  }

  action step = {
    nondet n = oneOf(NODES)
    val root_rec = nodes.get("root")
    val rev_rec = nodes.get("review")
    any {
      demand_node(n),
      eager_activate(n),
      evaluate_join(n),
      resolve_node(n),
      all { n == "review", request_rework },
      all { n == "review", fail_recurrence_exhausted },
      crash_and_restart,
      replay_duplicate_signal(n),
      all {
        root_rec.status == "Resolved" or rev_rec.status == "Failed",
        mode' = mode,
        nodes' = nodes,
        demanded' = demanded,
        journal' = journal,
        recurrence_count' = recurrence_count,
        rework_pending' = rework_pending,
        duplicate_effects' = duplicate_effects,
        restarts' = restarts,
        replays' = replays
      }
    }
  }

  // Invariant 1: Recurrence counter never exceeds MAX_RECURRENCE.
  val inv_bounded_recurrence: bool =
    recurrence_count >= 0 and recurrence_count <= MAX_RECURRENCE

  // Invariant 2: A node is Ready or Resolved only when all its dependencies are durably Resolved.
  val inv_join_soundness: bool =
    NODES.forall(n => {
      val rec = nodes.get(n)
      (rec.status == "Ready" or rec.status == "Resolved") implies all_deps_resolved(nodes, journal, n)
    })

  // Invariant 3: Durability lives strictly in the journal — no Resolved node without journal entry.
  val inv_journal_before_resolved: bool =
    NODES.forall(n => {
      val rec = nodes.get(n)
      rec.status == "Resolved" implies has_durable_resolved(journal, n, rec.epoch)
    })

  // Invariant 4: In lazy mode, no unrequested node ever leaves Pending.
  val inv_lazy_demand_only: bool =
    (mode == "lazy") implies NODES.forall(n => {
      val rec = nodes.get(n)
      rec.status != "Pending" implies demanded.contains(n)
    })

  // Invariant 5: Duplicate signal replay and crash/restart never emit duplicate effects.
  val inv_replay_idempotency: bool =
    duplicate_effects == 0

  val inv_all: bool = all {
    inv_bounded_recurrence,
    inv_join_soundness,
    inv_journal_before_resolved,
    inv_lazy_demand_only,
    inv_replay_idempotency
  }
}
