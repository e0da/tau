// -*- mode: Bluespec; -*-
// Model 0026: Declarative PR Review Quorum Policy & Draft-PR Chronicle (#772, #665, #637).
//
// Models two-tier PR review groups (tier_1 github_app reviewers, tier_2 human_sovereign
// approvers), Draft-to-Ready and Ready-to-Merge transition policies, additive fixup
// commits with stale-approval invalidation, and non-author/disjoint quorum enforcement.

module review_quorum_policy {
  pure val AUTHOR: str = "integrator_bot"
  pure val TIER_1_MEMBERS: Set[str] = Set("bot_r1", "bot_r2")
  pure val TIER_2_MEMBERS: Set[str] = Set("human_1", "human_2")
  pure val REVIEWERS: Set[str] = TIER_1_MEMBERS.union(TIER_2_MEMBERS)

  pure val MAX_HEADS: int = 4
  pure val MAX_THREADS: int = 3
  pure val MAX_DECISIONS: int = 2

  pure def principal_kind(p: str): str = {
    if (TIER_2_MEMBERS.contains(p)) "human_sovereign"
    else "github_app"
  }

  pure def in_group(p: str, g: str): bool = {
    if (g == "group.tier_1") TIER_1_MEMBERS.contains(p)
    else if (g == "group.tier_2") TIER_2_MEMBERS.contains(p)
    else false
  }

  type ReviewRecord = {
    head_id: int,
    verdict: str // "APPROVE" | "REQUEST_CHANGES"
  }

  type PrState = {
    status: str,                  // "unopened" | "draft" | "ready" | "merged"
    author: str,                  // "" | "integrator_bot"
    head_id: int,                 // 0 when unopened; 1..MAX_HEADS when open/merged
    retained_heads: Set[int],     // all heads pushed and retained (additive history)
    reviewed_heads: Set[int],     // all heads that received at least one review
    open_threads: int,            // 0..MAX_THREADS
    unresolved_decisions: int,    // 0..MAX_DECISIONS
    ci_green: bool,
    was_ready: bool,              // true iff PR legitimately reached "ready" on current cycle
    reviews: str -> ReviewRecord, // latest review per reviewer principal
    credited_approvers: Set[str]  // approvers credited to policy quorum slots
  }

  var pr: PrState

  pure def current_approvers_for_group(st: PrState, group_name: str): Set[str] = {
    st.reviews.keys().filter(r =>
      r != st.author
      and in_group(r, group_name)
      and st.reviews.get(r).verdict == "APPROVE"
      and st.reviews.get(r).head_id == st.head_id
    )
  }

  pure def has_active_changes_requested(st: PrState): bool = {
    st.reviews.keys().exists(r => st.reviews.get(r).verdict == "REQUEST_CHANGES")
  }

  pure def tier1_valid_approvers(st: PrState): Set[str] = {
    current_approvers_for_group(st, "group.tier_1")
  }

  pure def tier2_valid_approvers(st: PrState): Set[str] = {
    current_approvers_for_group(st, "group.tier_2")
      .exclude(tier1_valid_approvers(st))
  }

  pure def draft_to_ready_holds(st: PrState): bool = all {
    st.head_id >= 1,
    st.ci_green,
    st.open_threads == 0,
    st.unresolved_decisions == 0,
    not(has_active_changes_requested(st)),
    tier1_valid_approvers(st).size() >= 1
  }

  action init = {
    pr' = {
      status: "unopened",
      author: "",
      head_id: 0,
      retained_heads: Set(),
      reviewed_heads: Set(),
      open_threads: 0,
      unresolved_decisions: 0,
      ci_green: false,
      was_ready: false,
      reviews: Map(),
      credited_approvers: Set()
    }
  }

  action open_draft_pr(initial_decisions: int): bool = all {
    pr.status == "unopened",
    initial_decisions >= 0,
    initial_decisions <= MAX_DECISIONS,
    pr' = {
      status: "draft",
      author: AUTHOR,
      head_id: 1,
      retained_heads: Set(1),
      reviewed_heads: Set(),
      open_threads: 0,
      unresolved_decisions: initial_decisions,
      ci_green: false,
      was_ready: false,
      reviews: Map(),
      credited_approvers: Set()
    }
  }

  action run_ci_green: bool = all {
    pr.status == "draft" or pr.status == "ready",
    not(pr.ci_green),
    pr' = { ...pr, ci_green: true }
  }

  action reviewer_request_changes(r: str): bool = {
    val next_threads = if (pr.open_threads < MAX_THREADS) pr.open_threads + 1 else pr.open_threads
    all {
      pr.status == "draft" or pr.status == "ready",
      REVIEWERS.contains(r),
      r != pr.author,
      pr' = {
        ...pr,
        status: "draft",
        was_ready: false,
        credited_approvers: Set(),
        open_threads: next_threads,
        reviewed_heads: pr.reviewed_heads.union(Set(pr.head_id)),
        reviews: pr.reviews.put(r, { head_id: pr.head_id, verdict: "REQUEST_CHANGES" })
      }
    }
  }

  action push_fixup_commit: bool = {
    val next_head = pr.head_id + 1
    all {
      pr.status == "draft" or pr.status == "ready",
      pr.head_id < MAX_HEADS,
      pr' = {
        ...pr,
        status: "draft",
        was_ready: false,
        credited_approvers: Set(),
        head_id: next_head,
        retained_heads: pr.retained_heads.union(Set(next_head)),
        ci_green: false
      }
    }
  }

  action resolve_thread: bool = all {
    pr.status == "draft" or pr.status == "ready",
    pr.open_threads > 0,
    pr' = { ...pr, open_threads: pr.open_threads - 1 }
  }

  action resolve_decision: bool = all {
    pr.status == "draft",
    pr.unresolved_decisions > 0,
    pr' = { ...pr, unresolved_decisions: pr.unresolved_decisions - 1 }
  }

  action reviewer_approve(r: str): bool = {
    val can_clear =
      not(pr.reviews.keys().contains(r))
      or pr.reviews.get(r).verdict != "REQUEST_CHANGES"
      or pr.head_id > pr.reviews.get(r).head_id
    all {
      pr.status == "draft" or pr.status == "ready",
      REVIEWERS.contains(r),
      r != pr.author,
      can_clear,
      pr' = {
        ...pr,
        reviewed_heads: pr.reviewed_heads.union(Set(pr.head_id)),
        reviews: pr.reviews.put(r, { head_id: pr.head_id, verdict: "APPROVE" })
      }
    }
  }

  action promote_to_ready: bool = all {
    pr.status == "draft",
    draft_to_ready_holds(pr),
    pr' = {
      ...pr,
      status: "ready",
      was_ready: true,
      credited_approvers: tier1_valid_approvers(pr)
    }
  }

  action merge_pr: bool = {
    val t1 = tier1_valid_approvers(pr)
    val t2 = tier2_valid_approvers(pr)
    all {
      pr.status == "ready",
      draft_to_ready_holds(pr),
      t2.size() >= 1,
      pr' = {
        ...pr,
        status: "merged",
        credited_approvers: t1.union(t2)
      }
    }
  }

  action stutter_merged: bool = all {
    pr.status == "merged",
    pr' = pr
  }

  action step = {
    nondet r = oneOf(REVIEWERS)
    nondet init_dec = oneOf(Set(0, 1))
    any {
      open_draft_pr(init_dec),
      run_ci_green,
      reviewer_request_changes(r),
      push_fixup_commit,
      resolve_thread,
      resolve_decision,
      reviewer_approve(r),
      promote_to_ready,
      merge_pr,
      stutter_merged
    }
  }

  // --- Safety Invariants ---

  // 1. A PR never merges directly from Draft without first passing through Ready.
  val inv_draft_never_merges: bool =
    (pr.status == "merged") implies pr.was_ready

  // 2. Merged PR holds >= 1 current-head approval from a human_sovereign tier_2
  //    reviewer distinct from the author and disjoint from tier_1.
  val inv_human_quorum_at_merge: bool =
    (pr.status == "merged") implies (
      tier2_valid_approvers(pr).size() >= 1
      and tier2_valid_approvers(pr).forall(r => principal_kind(r) == "human_sovereign")
    )

  // 3. Ready and merged PRs hold >= 1 current-head approval from a non-author tier_1 reviewer.
  val inv_bot_quorum_at_ready_and_merge: bool =
    (pr.status == "ready" or pr.status == "merged") implies (
      tier1_valid_approvers(pr).size() >= 1
    )

  // 4. Ready and merged PRs have zero open feedback and green CI.
  val inv_no_loose_threads_at_ready_or_merge: bool =
    (pr.status == "ready" or pr.status == "merged") implies (
      pr.open_threads == 0
      and pr.unresolved_decisions == 0
      and not(has_active_changes_requested(pr))
      and pr.ci_green
    )

  // 5. The PR author never appears in valid quorum approvers or credited approvers.
  val inv_no_self_approval: bool =
    not(pr.credited_approvers.contains(pr.author))
    and not(pr.reviews.keys().contains(pr.author))

  // 6. Every reviewed head is retained in additive history (no amend/loss of reviewed heads).
  val inv_reviewed_heads_retained: bool =
    pr.reviewed_heads.subseteq(pr.retained_heads)

  val inv_all: bool = all {
    inv_draft_never_merges,
    inv_human_quorum_at_merge,
    inv_bot_quorum_at_ready_and_merge,
    inv_no_loose_threads_at_ready_or_merge,
    inv_no_self_approval,
    inv_reviewed_heads_retained
  }
}
