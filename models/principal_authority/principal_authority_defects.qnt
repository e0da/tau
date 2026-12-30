// -*- mode: Bluespec; -*-
// Model 0023 Seeded Defects & Fault-Containment Proofs.
//
// Each seeded defect demonstrates an unguarded failure breaking its target invariant,
// paired with the guarded (mitigated) step and an anti-deadlock progress witness.

module principal_authority_defects {
  import principal_authority.* from "./principal_authority"

  // Defect 1: Reviewer bot posts an APPROVED review satisfying required_approving_review_count == 1
  // without human sovereign approval.
  action defect_review_bot_approves(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "open",
      st.base == "main",
      st.auto_merge_armed,
      st.review_check_passed,
      not(st.human_approved),
      prs' = prs.set(pr, {
        ...st,
        status: "merged",
        auto_merge_armed: false,
        merged_into: st.base,
        approvers: st.approvers.union(Set("reviewer_bot"))
      }),
      writes' = writes.union(Set({ actor: "reviewer_bot", repo: st.repo, op: "review" }))
    }
  }

  // Defect 2: Arming auto-merge on a stacked PR whose base != "main" and merging it prematurely.
  action defect_arm_auto_merge_non_main(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "open",
      st.base != "main",
      prs' = prs.set(pr, { ...st, auto_merge_armed: true }),
      writes' = writes.union(Set({ actor: "integrator_bot", repo: st.repo, op: "arm_auto_merge" }))
    }
  }

  // Defect 3: Foreign principal from boundary_b posts a review on repo_a (boundary_a).
  action defect_cross_boundary_review(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "open",
      prs' = prs,
      writes' = writes.union(Set({ actor: "foreign_bot", repo: st.repo, op: "review" }))
    }
  }

  // Defect 4: Reviewer bot posts check-run-only tau / review with no visible COMMENT PR review.
  action defect_check_run_only_review(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "open",
      not(st.review_check_passed),
      principal_boundary("reviewer_bot") == repo_boundary(st.repo),
      prs' = prs.set(pr, { ...st, review_check_passed: true, review_comment_visible: false }),
      writes' = writes.union(Set({ actor: "reviewer_bot", repo: st.repo, op: "check_run" }))
    }
  }

  action step_defect_review_bot_approves = {
    nondet pr = oneOf(PRS)
    any {
      integrator_open_pr(pr),
      reviewer_post_check_run(pr),
      arm_auto_merge_pointer(pr),
      defect_review_bot_approves(pr)
    }
  }

  action step_mitigated_review_bot_approves = step

  action step_defect_arm_auto_merge_non_main = {
    nondet pr = oneOf(PRS)
    any {
      integrator_open_pr(pr),
      defect_arm_auto_merge_non_main(pr)
    }
  }

  action step_mitigated_arm_auto_merge_non_main = step

  action step_defect_cross_boundary_review = {
    nondet pr = oneOf(PRS)
    any {
      integrator_open_pr(pr),
      defect_cross_boundary_review(pr)
    }
  }

  action step_mitigated_cross_boundary_review = step

  action step_defect_check_run_only_review = {
    nondet pr = oneOf(PRS)
    any {
      integrator_open_pr(pr),
      defect_check_run_only_review(pr)
    }
  }

  action step_mitigated_check_run_only_review = step

  // Anti-deadlock progress witnesses (negated: violated when the guarded system makes progress).
  val inv_progress_human_sovereignty: bool =
    not(PRS.exists(p => prs.get(p).status == "merged" and prs.get(p).human_approved))

  val inv_progress_auto_merge_pointer: bool =
    not(prs.get("p1").status == "merged" and prs.get("p2").base == "main")

  val inv_progress_trust_boundary_isolation: bool =
    not(writes.exists(w => w.actor == "reviewer_bot" and w.repo == "repo_a"))

  val inv_progress_review_visibility: bool =
    not(PRS.exists(p => prs.get(p).review_check_passed and prs.get(p).review_comment_visible))
}
