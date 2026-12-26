// -*- mode: Bluespec; -*-
// Model 0026 Seeded Defects & Fault-Containment Proofs (#772).
//
// Each seeded defect demonstrates an unguarded failure breaking its target invariant,
// paired with the guarded (mitigated) step and an anti-deadlock progress witness.

module review_quorum_policy_defects {
  import review_quorum_policy.* from "./review_quorum_policy"

  // Defect 1: Two tier_1 bots approve (total count == 2) and merge without any tier_2 human approval.
  action defect_two_tier1_bots_bypass_human_quorum: bool = {
    val t1 = tier1_valid_approvers(pr)
    val t2 = tier2_valid_approvers(pr)
    all {
      pr.status == "ready",
      draft_to_ready_holds(pr),
      t1.size() >= 2,
      t2.size() == 0,
      pr' = {
        ...pr,
        status: "merged",
        credited_approvers: t1
      }
    }
  }

  // Defect 2: Two tier_2 humans approve (total count == 2) and promote to Ready without tier_1 bot approval.
  action defect_two_tier2_humans_skip_tier1_quorum: bool = {
    val t1 = tier1_valid_approvers(pr)
    val t2 = tier2_valid_approvers(pr)
    all {
      pr.status == "draft",
      pr.ci_green,
      pr.open_threads == 0,
      pr.unresolved_decisions == 0,
      not(has_active_changes_requested(pr)),
      t1.size() == 0,
      t2.size() >= 2,
      pr' = {
        ...pr,
        status: "ready",
        was_ready: true,
        dirty_since_ready: false,
        credited_approvers: t2
      }
    }
  }

  // Defect 3: Promoting Draft -> Ready while open_threads > 0.
  action defect_open_thread_escapes_to_ready: bool = all {
    pr.status == "draft",
    pr.ci_green,
    pr.open_threads > 0,
    pr.unresolved_decisions == 0,
    tier1_valid_approvers(pr).size() >= 1,
    pr' = {
      ...pr,
      status: "ready",
      was_ready: true,
      dirty_since_ready: false,
      credited_approvers: tier1_valid_approvers(pr)
    }
  }

  // Defect 4: PR author posts an approval and credits itself toward a quorum slot.
  action defect_author_self_approves_slot: bool = all {
    pr.status == "draft",
    pr.author != "",
    pr' = {
      ...pr,
      reviewed_heads: pr.reviewed_heads.union(Set(pr.head_id)),
      reviews: pr.reviews.put(pr.author, { head_id: pr.head_id, verdict: "APPROVED" }),
      credited_approvers: pr.credited_approvers.union(Set(pr.author))
    }
  }

  // Defect 5: Merging using a stale tier_2 approval from an older head_id after a fixup commit.
  action defect_stale_approval_merges_after_fixup: bool = {
    val stale_humans = pr.reviews.keys().filter(r =>
      r != pr.author
      and in_group(r, "group.tier_2")
      and pr.reviews.get(r).verdict == "APPROVED"
      and pr.reviews.get(r).head_id < pr.head_id
    )
    all {
      pr.status == "ready",
      draft_to_ready_holds(pr),
      tier2_valid_approvers(pr).size() == 0,
      stale_humans.size() >= 1,
      pr' = {
        ...pr,
        status: "merged",
        credited_approvers: tier1_valid_approvers(pr).union(stale_humans)
      }
    }
  }

  // Defect 6: Overlapping reviewer (human_1 in both group.tier_2 and group.security)
  // approves alone on a security-touching PR and merges claiming both allow_overlap: false slots.
  action defect_overlapping_reviewer_double_counts: bool = {
    val t1 = tier1_valid_approvers(pr)
    val t2 = tier2_valid_approvers(pr)
    val sec = security_valid_approvers(pr)
    all {
      pr.status == "ready",
      pr.touches_security,
      draft_to_ready_holds(pr),
      t2.size() >= 1,
      sec.size() >= 1,
      not(has_disjoint_merge_quorum(pr)),
      pr' = {
        ...pr,
        status: "merged",
        credited_approvers: t1.union(t2).union(sec)
      }
    }
  }

  // --- Fault-containment step pairs ---

  action step_defect_two_tier1_bots_bypass_human_quorum = {
    nondet r = oneOf(TIER_1_MEMBERS)
    any {
      open_draft_pr("integrator_bot", 0, false),
      run_ci_green,
      reviewer_approve(r),
      promote_to_ready,
      defect_two_tier1_bots_bypass_human_quorum,
      stutter_merged
    }
  }

  action step_mitigated_two_tier1_bots_bypass_human_quorum = step

  action step_defect_two_tier2_humans_skip_tier1_quorum = {
    nondet r = oneOf(TIER_2_MEMBERS)
    any {
      open_draft_pr("integrator_bot", 0, false),
      run_ci_green,
      reviewer_approve(r),
      defect_two_tier2_humans_skip_tier1_quorum,
      stutter_merged
    }
  }

  action step_mitigated_two_tier2_humans_skip_tier1_quorum = step

  action step_defect_open_thread_escapes_to_ready = {
    nondet r = oneOf(TIER_1_MEMBERS)
    any {
      open_draft_pr("integrator_bot", 0, false),
      run_ci_green,
      reviewer_request_changes(r),
      push_fixup_commit,
      reviewer_approve(r),
      defect_open_thread_escapes_to_ready,
      stutter_merged
    }
  }

  action step_mitigated_open_thread_escapes_to_ready = step

  action step_defect_author_self_approves_slot = {
    nondet a = oneOf(AUTHORS)
    any {
      open_draft_pr(a, 0, false),
      defect_author_self_approves_slot,
      stutter_merged
    }
  }

  action step_mitigated_author_self_approves_slot = step

  action step_defect_stale_approval_merges_after_fixup = {
    nondet r = oneOf(REVIEWERS)
    any {
      open_draft_pr("integrator_bot", 0, false),
      run_ci_green,
      reviewer_approve(r),
      push_fixup_commit,
      promote_to_ready,
      defect_stale_approval_merges_after_fixup,
      stutter_merged
    }
  }

  action step_mitigated_stale_approval_merges_after_fixup = step

  action step_defect_overlapping_reviewer_double_counts = {
    nondet r = oneOf(Set("bot_r1", "human_1"))
    any {
      open_draft_pr("integrator_bot", 0, true),
      run_ci_green,
      reviewer_approve(r),
      promote_to_ready,
      defect_overlapping_reviewer_double_counts,
      stutter_merged
    }
  }

  action step_mitigated_overlapping_reviewer_double_counts = step

  // --- Anti-deadlock progress witnesses (negated: violated when the guarded system makes progress) ---

  val inv_progress_human_quorum_at_merge: bool =
    not(pr.status == "merged" and tier2_valid_approvers(pr).size() >= 1)

  val inv_progress_bot_quorum_at_ready_and_merge: bool =
    not(pr.status == "ready" and not(pr.dirty_since_ready) and tier1_valid_approvers(pr).size() >= 1)

  val inv_progress_no_loose_threads_at_ready_or_merge: bool =
    not(
      pr.status == "ready"
      and not(pr.dirty_since_ready)
      and pr.open_threads == 0
      and pr.unresolved_decisions == 0
      and pr.ci_green
    )

  val inv_progress_no_self_approval: bool =
    not(
      pr.status == "merged"
      and pr.author == "human_1"
      and pr.credited_approvers.size() >= 2
      and not(pr.credited_approvers.contains(pr.author))
    )

  val inv_progress_fresh_approval_after_fixup: bool =
    not(
      pr.status == "merged"
      and pr.head_id >= 2
      and tier2_valid_approvers(pr).size() >= 1
    )

  val inv_progress_disjoint_quorum_slots: bool =
    not(
      pr.status == "merged"
      and pr.touches_security
      and has_disjoint_merge_quorum(pr)
    )
}
