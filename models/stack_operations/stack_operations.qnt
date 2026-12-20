// -*- mode: Bluespec; -*-
// Model 0022: Stack Operations & Single-Stack Integrator Guard (#468, #552, #654).
//
// Models builder-local commits, single-integrator pushes and PR opens,
// single-active-stack enforcement with explicit reasoned exemptions,
// sound merge-point selection across stacked PRs, and local-only sync
// after a downstack PR merges into main.

module stack_operations {
  import basic_spells.* from "../spells/basic_spells"
  import tau_primitives.* from "../spells/tau_primitives"

  pure val PRS: Set[str] = Set("p1", "p2", "p3")
  pure val ACTORS: Set[str] = Set("integrator", "builder_a", "builder_b")
  pure val INTEGRATOR: str = "integrator"

  type PRState = {
    status: str,
    base: str,
    ci_green: bool,
    approved: bool,
    draft: bool,
    parallel_exempt: bool,
    retargeted_after_merge: bool,
    local_synced: bool
  }

  type PushRecord = {
    actor: str,
    pr: str,
    after_downstack_merge: bool
  }

  var prs: str -> PRState
  var pushes: Set[PushRecord]
  var selected_merge_point: str

  pure val EMPTY_PR: PRState = {
    status: "uncreated",
    base: "",
    ci_green: false,
    approved: false,
    draft: true,
    parallel_exempt: false,
    retargeted_after_merge: false,
    local_synced: false
  }

  pure def pr_shippable(st: PRState): bool =
    require(st.status == "open" and st.ci_green and st.approved and not(st.draft))

  pure def shippable_verdict(st: PRState): Verdict3 =
    if (st.status != "open") Abstain
    else if (pr_shippable(st)) Pass
    else Fail

  def chain_shippable(p: str): bool = {
    val st = prs.get(p)
    if (not(pr_shippable(st))) false
    else if (st.base == "main") true
    else if (PRS.contains(st.base)) {
      val b1 = prs.get(st.base)
      if (b1.status == "merged") true
      else if (not(pr_shippable(b1))) false
      else if (b1.base == "main") true
      else if (PRS.contains(b1.base)) {
        val b2 = prs.get(b1.base)
        b2.status == "merged" or pr_shippable(b2)
      } else false
    } else false
  }

  def open_unexempt_main_prs: Set[str] =
    PRS.filter(p =>
      prs.get(p).status == "open" and
      prs.get(p).base == "main" and
      not(prs.get(p).parallel_exempt)
    )

  def creates_cycle(p: str, base: str): bool =
    if (base == "main") false
    else if (base == p) true
    else if (PRS.contains(base)) {
      val b1 = prs.get(base).base
      if (b1 == p) true
      else if (PRS.contains(b1)) prs.get(b1).base == p
      else false
    } else false

  action init = all {
    prs' = PRS.mapBy(_ => EMPTY_PR),
    pushes' = Set(),
    selected_merge_point' = "",
  }

  action builder_commit_local(actor: str, p: str): bool = {
    val st = prs.get(p)
    all {
      ACTORS.contains(actor),
      st.status == "uncreated",
      prs' = prs.set(p, { ...st, status: "local" }),
      pushes' = pushes,
      selected_merge_point' = selected_merge_point,
    }
  }

  action integrator_open_pr(p: str, base: str, exempt: bool): bool = {
    val st = prs.get(p)
    all {
      st.status == "local",
      base == "main" or (
        PRS.contains(base) and
        prs.get(base).status == "open" and
        not(PRS.exists(q => prs.get(q).status == "open" and prs.get(q).base == base))
      ),
      not(creates_cycle(p, base)),
      (base != "main" or exempt or setIsEmpty(open_unexempt_main_prs)),
      prs' = prs.set(p, {
        ...st,
        status: "open",
        base: base,
        parallel_exempt: (base == "main" and exempt)
      }),
      pushes' = setAdd(pushes, {
        actor: INTEGRATOR,
        pr: p,
        after_downstack_merge: false
      }),
      selected_merge_point' = selected_merge_point,
    }
  }

  action mark_ci_green(p: str): bool = {
    val st = prs.get(p)
    all {
      st.status == "open",
      not(st.ci_green),
      prs' = prs.set(p, { ...st, ci_green: true }),
      pushes' = pushes,
      selected_merge_point' = "",
    }
  }

  action approve_pr(p: str): bool = {
    val st = prs.get(p)
    all {
      st.status == "open",
      not(st.approved),
      prs' = prs.set(p, { ...st, approved: true }),
      pushes' = pushes,
      selected_merge_point' = "",
    }
  }

  action mark_ready(p: str): bool = {
    val st = prs.get(p)
    all {
      st.status == "open",
      st.draft,
      prs' = prs.set(p, { ...st, draft: false }),
      pushes' = pushes,
      selected_merge_point' = "",
    }
  }

  action select_merge_point(p: str): bool = all {
    PRS.contains(p),
    chain_shippable(p),
    not(PRS.exists(q => prs.get(q).base == p and chain_shippable(q))),
    selected_merge_point' = p,
    prs' = prs,
    pushes' = pushes,
  }

  action merge_downstack_pr(p: str): bool = {
    val st = prs.get(p)
    all {
      st.status == "open",
      st.base == "main",
      pr_shippable(st),
      prs' = PRS.mapBy(q =>
        if (q == p) { ...st, status: "merged" }
        else if (prs.get(q).status == "open" and prs.get(q).base == p) {
          ...prs.get(q),
          base: "main",
          retargeted_after_merge: true,
          parallel_exempt: st.parallel_exempt
        }
        else prs.get(q)
      ),
      pushes' = pushes,
      selected_merge_point' = if (selected_merge_point == p) "" else selected_merge_point,
    }
  }

  action local_sync_after_merge(p: str): bool = {
    val st = prs.get(p)
    all {
      st.status == "open",
      st.retargeted_after_merge,
      not(st.local_synced),
      prs' = prs.set(p, { ...st, local_synced: true }),
      pushes' = pushes,
      selected_merge_point' = selected_merge_point,
    }
  }

  action step = any {
    nondet actor = ACTORS.oneOf()
    nondet p = PRS.oneOf()
    builder_commit_local(actor, p),

    nondet p = PRS.oneOf()
    nondet base = Set("main", "p1", "p2", "p3").oneOf()
    nondet exempt = Set(false, true).oneOf()
    integrator_open_pr(p, base, exempt),

    nondet p = PRS.oneOf()
    mark_ci_green(p),

    nondet p = PRS.oneOf()
    approve_pr(p),

    nondet p = PRS.oneOf()
    mark_ready(p),

    nondet p = PRS.oneOf()
    select_merge_point(p),

    nondet p = PRS.oneOf()
    merge_downstack_pr(p),

    nondet p = PRS.oneOf()
    local_sync_after_merge(p),
  }

  // --- Invariants ---

  // 1. At most one active base=main stack exists unless an explicit reasoned exemption is recorded (#654).
  val inv_single_active_stack: bool =
    open_unexempt_main_prs.size() <= 1

  // 2. Builders only commit to isolated local branches; only the single repo integrator pushes shared branches (#468).
  val inv_only_integrator_pushes_shared: bool =
    pushes.forall(rec => rec.actor == INTEGRATOR)

  // 3. After a downstack PR merges into main, upstack branches do NOT force-push as a reaction (#494/#552).
  val inv_no_push_after_downstack_merge: bool =
    pushes.forall(rec => not(rec.after_downstack_merge))

  // 4. The selected merge point is always the highest PR in the stack whose entire downstack is green,
  //    approved, and shippable.
  val inv_merge_point_sound: bool =
    selected_merge_point == "" or (
      chain_shippable(selected_merge_point) and
      not(PRS.exists(q => prs.get(q).base == selected_merge_point and chain_shippable(q)))
    )

  val inv_all: bool = all {
    inv_single_active_stack,
    inv_only_integrator_pushes_shared,
    inv_no_push_after_downstack_merge,
    inv_merge_point_sound,
  }
}
