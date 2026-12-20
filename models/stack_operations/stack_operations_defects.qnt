// -*- mode: Bluespec; -*-
// Seeded-defect and 3-part fault-containment proofs for Model 0022.

module stack_operations_defects {
  import stack_operations.* from "./stack_operations"

  // --- 1. parallel_main_pr ---
  // Unguarded: opens a second base=main PR without an explicit exemption.
  action open_pr_no_single_stack_guard(p: str): bool = {
    val st = prs.get(p)
    all {
      st.status == "local",
      open_unexempt_main_prs.size() >= 1,
      prs' = prs.set(p, {
        ...st,
        status: "open",
        base: "main",
        parallel_exempt: false
      }),
      pushes' = pushes.union(Set({
        actor: INTEGRATOR,
        pr: p,
        after_downstack_merge: false
      })),
      selected_merge_point' = selected_merge_point,
    }
  }

  action step_defect_parallel_main_pr = any {
    step,
    nondet p = PRS.oneOf()
    open_pr_no_single_stack_guard(p),
  }

  action step_mitigated_parallel_main_pr = step

  val inv_progress_parallel_main_pr: bool =
    not(PRS.exists(p => prs.get(p).status == "open" and prs.get(p).base != "main"))

  // --- 2. builder_direct_push ---
  // Unguarded: a builder pushes directly to a shared branch instead of committing locally.
  action builder_push_direct(actor: str, p: str): bool = {
    val st = prs.get(p)
    all {
      ACTORS.contains(actor),
      actor != INTEGRATOR,
      st.status == "local",
      prs' = prs,
      pushes' = pushes.union(Set({
        actor: actor,
        pr: p,
        after_downstack_merge: false
      })),
      selected_merge_point' = selected_merge_point,
    }
  }

  action step_defect_builder_direct_push = any {
    step,
    nondet actor = ACTORS.oneOf()
    nondet p = PRS.oneOf()
    builder_push_direct(actor, p),
  }

  action step_mitigated_builder_direct_push = step

  val inv_progress_builder_direct_push: bool =
    not(PRS.exists(p => prs.get(p).status == "merged"))

  // --- 3. premature_push_after_merge ---
  // Unguarded: force-pushes an upstack branch as a reaction to downstack merge.
  action push_after_downstack_merge(p: str): bool = {
    val st = prs.get(p)
    all {
      st.status == "open",
      st.retargeted_after_merge,
      prs' = prs,
      pushes' = pushes.union(Set({
        actor: INTEGRATOR,
        pr: p,
        after_downstack_merge: true
      })),
      selected_merge_point' = selected_merge_point,
    }
  }

  action step_defect_premature_push_after_merge = any {
    step,
    nondet p = PRS.oneOf()
    push_after_downstack_merge(p),
  }

  action step_mitigated_premature_push_after_merge = step

  val inv_progress_premature_push_after_merge: bool =
    not(PRS.exists(p => prs.get(p).retargeted_after_merge and prs.get(p).local_synced))

  // --- 4. stale_merge_point ---
  // Unguarded: selects a shippable upstack PR as merge point without checking its downstack.
  action select_merge_point_unchecked(p: str): bool = {
    val st = prs.get(p)
    all {
      PRS.contains(p),
      pr_shippable(st),
      not(chain_shippable(p)),
      selected_merge_point' = p,
      prs' = prs,
      pushes' = pushes,
    }
  }

  action step_defect_stale_merge_point = any {
    step,
    nondet p = PRS.oneOf()
    select_merge_point_unchecked(p),
  }

  action step_mitigated_stale_merge_point = step

  val inv_progress_stale_merge_point: bool =
    not(selected_merge_point != "" and prs.get(selected_merge_point).base != "main")
}
