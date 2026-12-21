// -*- mode: Bluespec; -*-
// Model 0025 Seeded Defects & Fault-Containment Proofs (#675).
//
// Each seeded defect demonstrates an unguarded fault breaking its target invariant,
// paired with the guarded (mitigated) step and an anti-deadlock progress witness.

module durable_resolver_defects {
  import durable_resolver.* from "./spec"

  // Defect 1: Unbounded recurrence ignores MAX_RECURRENCE and loops forever.
  action defect_unbounded_recurrence: bool = {
    val rev = nodes.get("review")
    val fix = nodes.get("fixup")
    all {
      rev.status == "Resolved",
      recurrence_count >= MAX_RECURRENCE,
      mode' = mode,
      demanded' = demanded.union(Set("fixup")),
      recurrence_count' = recurrence_count + 1,
      rework_pending' = true,
      journal' = journal.union(Set({ node: "review", epoch: rev.epoch, outcome: "Rework" })),
      nodes' = nodes
        .set("fixup", { status: "Ready", epoch: fix.epoch + 1 })
        .set("review", { status: "Waiting", epoch: rev.epoch + 1 }),
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Defect 2: Premature join fires root when verify is not yet Resolved.
  action defect_premature_join_fire: bool = {
    val root_rec = nodes.get("root")
    all {
      root_rec.status == "Waiting",
      not(all_deps_resolved(nodes, journal, "root")),
      mode' = mode,
      demanded' = demanded,
      nodes' = nodes.set("root", { ...root_rec, status: "Ready" }),
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Defect 3: Ephemeral resolution marks a node Resolved without persisting to the journal.
  action defect_ephemeral_resolve(n: str): bool = {
    val cur = nodes.get(n)
    all {
      cur.status == "Ready",
      not(has_durable_resolved(journal, n, cur.epoch)),
      mode' = mode,
      demanded' = demanded,
      nodes' = nodes.set(n, { ...cur, status: "Resolved" }),
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects,
      restarts' = restarts,
      replays' = replays
    }
  }

  // Defect 4: Lazy scheduling violation activates an undemanded node in lazy mode.
  action defect_lazy_unrequested_work(n: str): bool = {
    val cur = nodes.get(n)
    all {
      mode == "lazy",
      cur.status == "Pending",
      not(demanded.contains(n)),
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

  // Defect 5: Non-idempotent replay emits a duplicate effect on redelivered signal.
  action defect_duplicate_replay_effect(n: str): bool = {
    val cur = nodes.get(n)
    all {
      has_durable_resolved(journal, n, cur.epoch),
      mode' = mode,
      demanded' = demanded,
      nodes' = nodes,
      journal' = journal,
      recurrence_count' = recurrence_count,
      rework_pending' = rework_pending,
      duplicate_effects' = duplicate_effects + 1,
      restarts' = restarts,
      replays' = replays
    }
  }

  action step_defect_unbounded_recurrence = {
    nondet n = oneOf(NODES)
    any {
      demand_node(n),
      evaluate_join(n),
      resolve_node(n),
      request_rework,
      defect_unbounded_recurrence
    }
  }

  action step_mitigated_unbounded_recurrence = step

  action step_defect_premature_join_fire = {
    nondet n = oneOf(NODES)
    any {
      demand_node(n),
      defect_premature_join_fire
    }
  }

  action step_mitigated_premature_join_fire = step

  action step_defect_ephemeral_resolve = {
    nondet n = oneOf(NODES)
    any {
      demand_node(n),
      defect_ephemeral_resolve(n)
    }
  }

  action step_mitigated_ephemeral_resolve = step

  action step_defect_lazy_unrequested_work = {
    nondet n = oneOf(NODES)
    any {
      defect_lazy_unrequested_work(n),
      demand_node(n)
    }
  }

  action step_mitigated_lazy_unrequested_work = step

  action step_defect_duplicate_replay_effect = {
    nondet n = oneOf(NODES)
    any {
      demand_node(n),
      resolve_node(n),
      defect_duplicate_replay_effect(n)
    }
  }

  action step_mitigated_duplicate_replay_effect = step

  // Anti-deadlock progress witnesses (negated: violated when the guarded system makes progress).
  val inv_progress_bounded_recurrence: bool =
    not(recurrence_count >= 1 and nodes.get("review").status == "Resolved" and not(rework_pending))

  val inv_progress_join_soundness: bool =
    not(nodes.get("root").status == "Resolved")

  val inv_progress_journal_before_resolved: bool =
    not(restarts >= 1 and nodes.get("root").status == "Resolved")

  val inv_progress_lazy_demand_only: bool =
    not(mode == "lazy" and nodes.get("review").status == "Resolved")

  val inv_progress_replay_idempotency: bool =
    not(replays >= 1 and nodes.get("verify").status == "Resolved")
}
