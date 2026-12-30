// -*- mode: Bluespec; -*-
// Model 0023: Three-Principal GitHub Authority, Trust-Boundary Isolation, and Auto-Merge Pointer.
//
// Models human sovereignty, GitHub App separation of duties, strict trust-boundary
// isolation for all GitHub writes (including reviews and check runs), and the unique
// base==main auto-merge pointer across stacked PRs.

module principal_authority {
  pure val PRINCIPALS: Set[str] = Set(
    "human_sovereign",
    "integrator_bot",
    "reviewer_bot",
    "foreign_bot"
  )
  pure val REPOS: Set[str] = Set("repo_a", "repo_b")
  pure val PRS: Set[str] = Set("p1", "p2", "p3")

  pure def principal_boundary(p: str): str = {
    if (p == "foreign_bot") "boundary_b"
    else "boundary_a"
  }

  pure def principal_kind(p: str): str = {
    if (p == "human_sovereign") "human_sovereign"
    else "github_app"
  }

  pure def repo_boundary(r: str): str = {
    if (r == "repo_b") "boundary_b"
    else "boundary_a"
  }

  pure def pr_branch(pr: str): str = {
    if (pr == "p1") "feat/1"
    else if (pr == "p2") "feat/2"
    else "feat/3"
  }

  pure def initial_base(pr: str): str = {
    if (pr == "p1") "main"
    else if (pr == "p2") "feat/1"
    else "feat/2"
  }

  type PrState = {
    repo: str,
    status: str, // "unopened" | "open" | "merged"
    base: str,
    author: str,
    approvers: Set[str],
    human_approved: bool,
    review_check_passed: bool,
    review_comment_visible: bool,
    auto_merge_armed: bool,
    merged_into: str
  }

  type WriteRecord = {
    actor: str,
    repo: str,
    op: str
  }

  var prs: str -> PrState
  var writes: Set[WriteRecord]

  action init = all {
    prs' = Map(
      "p1" -> {
        repo: "repo_a",
        status: "unopened",
        base: "main",
        author: "",
        approvers: Set(),
        human_approved: false,
        review_check_passed: false,
        review_comment_visible: false,
        auto_merge_armed: false,
        merged_into: ""
      },
      "p2" -> {
        repo: "repo_a",
        status: "unopened",
        base: "feat/1",
        author: "",
        approvers: Set(),
        human_approved: false,
        review_check_passed: false,
        review_comment_visible: false,
        auto_merge_armed: false,
        merged_into: ""
      },
      "p3" -> {
        repo: "repo_a",
        status: "unopened",
        base: "feat/2",
        author: "",
        approvers: Set(),
        human_approved: false,
        review_check_passed: false,
        review_comment_visible: false,
        auto_merge_armed: false,
        merged_into: ""
      }
    ),
    writes' = Set()
  }

  action write_action(actor: str, repo: str, op: str): bool = all {
    principal_boundary(actor) == repo_boundary(repo),
    writes' = writes.union(Set({ actor: actor, repo: repo, op: op }))
  }

  action integrator_open_pr(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "unopened",
      principal_boundary("integrator_bot") == repo_boundary(st.repo),
      prs' = prs.set(pr, { ...st, status: "open", author: "integrator_bot" }),
      writes' = writes.union(Set({ actor: "integrator_bot", repo: st.repo, op: "open_pr" }))
    }
  }

  action reviewer_post_check_run(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "open",
      not(st.review_check_passed),
      principal_boundary("reviewer_bot") == repo_boundary(st.repo),
      prs' = prs.set(pr, { ...st, review_check_passed: true, review_comment_visible: true }),
      writes' = writes.union(Set(
        { actor: "reviewer_bot", repo: st.repo, op: "review" },
        { actor: "reviewer_bot", repo: st.repo, op: "check_run" }
      ))
    }
  }

  action reviewer_request_changes(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "open",
      st.review_check_passed,
      principal_boundary("reviewer_bot") == repo_boundary(st.repo),
      prs' = prs.set(pr, { ...st, review_check_passed: false, review_comment_visible: false }),
      writes' = writes.union(Set({ actor: "reviewer_bot", repo: st.repo, op: "review" }))
    }
  }

  action human_approve_pr(pr: str): bool = {
    val st = prs.get(pr)
    all {
      st.status == "open",
      not(st.human_approved),
      principal_boundary("human_sovereign") == repo_boundary(st.repo),
      prs' = prs.set(pr, {
        ...st,
        human_approved: true,
        approvers: st.approvers.union(Set("human_sovereign"))
      }),
      writes' = writes.union(Set({ actor: "human_sovereign", repo: st.repo, op: "review" }))
    }
  }

  action arm_auto_merge_pointer(pr: str): bool = {
    val st = prs.get(pr)
    val already_armed = PRS.filter(p =>
      prs.get(p).repo == st.repo and prs.get(p).status == "open" and prs.get(p).auto_merge_armed
    )
    all {
      st.status == "open",
      st.base == "main",
      not(st.auto_merge_armed),
      already_armed.size() == 0,
      principal_boundary("integrator_bot") == repo_boundary(st.repo),
      prs' = prs.set(pr, { ...st, auto_merge_armed: true }),
      writes' = writes.union(Set({ actor: "integrator_bot", repo: st.repo, op: "arm_auto_merge" }))
    }
  }

  action execute_auto_merge(pr: str): bool = {
    val st = prs.get(pr)
    val merged_branch = pr_branch(pr)
    all {
      st.status == "open",
      st.base == "main",
      st.auto_merge_armed,
      st.human_approved,
      st.review_check_passed,
      st.review_comment_visible,
      prs' = PRS.mapBy(p => {
        val cur = prs.get(p)
        if (p == pr) {
          { ...cur, status: "merged", auto_merge_armed: false, merged_into: cur.base }
        } else if (cur.repo == st.repo and cur.base == merged_branch) {
          // Retarget immediate upstack PR to main without force-push, preserving approvals.
          { ...cur, base: "main" }
        } else {
          cur
        }
      }),
      writes' = writes
    }
  }

  action step = {
    nondet pr = oneOf(PRS)
    nondet r = oneOf(REPOS)
    any {
      integrator_open_pr(pr),
      reviewer_post_check_run(pr),
      reviewer_request_changes(pr),
      human_approve_pr(pr),
      arm_auto_merge_pointer(pr),
      execute_auto_merge(pr),
      all { prs' = prs, write_action("foreign_bot", r, "review") },
      all { prs' = prs, writes' = writes }
    }
  }

  val inv_human_sovereignty: bool =
    PRS.forall(p => {
      val st = prs.get(p)
      st.status == "merged" implies (st.human_approved and st.review_check_passed)
    })

  val inv_auto_merge_pointer_base_only: bool =
    REPOS.forall(r => {
      val armed = PRS.filter(p =>
        prs.get(p).repo == r and prs.get(p).status == "open" and prs.get(p).auto_merge_armed
      )
      armed.size() <= 1 and armed.forall(p => prs.get(p).base == "main")
    })

  val inv_no_premature_stack_merge: bool =
    PRS.forall(p => {
      val st = prs.get(p)
      st.status == "merged" implies st.merged_into == "main"
    })

  val inv_trust_boundary_isolation: bool =
    writes.forall(w => principal_boundary(w.actor) == repo_boundary(w.repo))

  val inv_separation_of_duties: bool =
    PRS.forall(p => {
      val st = prs.get(p)
      (st.author != "" and principal_kind(st.author) == "github_app") implies
        not(st.approvers.contains(st.author))
    })

  val inv_review_visibility: bool =
    PRS.forall(p => {
      val st = prs.get(p)
      (st.review_check_passed or st.status == "merged") implies st.review_comment_visible
    })

  val inv_all: bool = all {
    inv_human_sovereignty,
    inv_auto_merge_pointer_base_only,
    inv_no_premature_stack_merge,
    inv_trust_boundary_isolation,
    inv_separation_of_duties,
    inv_review_visibility
  }
}
