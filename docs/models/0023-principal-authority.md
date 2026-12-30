---
id: model-0023-principal-authority
kind: model
status: active
title: Formal Model of Three-Principal GitHub Authority and Auto-Merge Pointer
applies_to: repo
depends_on:
  - guide-model-to-ship
evidence:
  - models/principal_authority/principal_authority.qnt
  - models/principal_authority/principal_authority_defects.qnt
  - py/tests/test_principal_authority_model.py
---

# Formal Model of Three-Principal GitHub Authority and Auto-Merge Pointer

Executable Quint model of three-principal GitHub authority, strict trust-boundary isolation for all GitHub writes (reviews and check runs included), and the unique `base == main` auto-merge pointer across stacked PRs.

- **Model:** [principal_authority.qnt](../../models/principal_authority/principal_authority.qnt)
- **Fault-containment proofs:** [principal_authority_defects.qnt](../../models/principal_authority/principal_authority_defects.qnt)
- **Test suite:** [test_principal_authority_model.py](../../py/tests/test_principal_authority_model.py)

## Scope & State Space

- **Principals & Trust Boundaries:** Three principals in `boundary_a` (`human_sovereign`, `integrator_bot`, `reviewer_bot`) plus `foreign_bot` in `boundary_b`, targeting `repo_a` (`boundary_a`) and `repo_b` (`boundary_b`).
- **Stacked PRs (`p1`, `p2`, `p3`):** `p1` targets `main`, `p2` targets `feat/1`, `p3` targets `feat/2`. Executing auto-merge on `p1` merges it into `main`, disarms its pointer, and retargets `p2` to `main` without force-pushing while preserving existing approvals.
- **Write Audit Log (`writes`):** Records every GitHub write (`open_pr`, `review`, `check_run`, `arm_auto_merge`) with `(actor, repo, op)`.

## Invariants

1. `inv_human_sovereignty` — Every merged PR has `human_approved == true` and `review_check_passed == true`.
2. `inv_auto_merge_pointer_base_only` — At most one open PR per repo has `auto_merge_armed == true`, and its `base == "main"`.
3. `inv_no_premature_stack_merge` — No PR ever merges into a non-`main` branch.
4. `inv_trust_boundary_isolation` — Every recorded GitHub write satisfies `principal_boundary(actor) == repo_boundary(repo)`.
5. `inv_separation_of_duties` — No `github_app` principal ever both authors and approves a PR.
6. `inv_review_visibility` — Every PR with `review_check_passed == true` or `status == "merged"` has a visible exact-head native `COMMENT` review (`review_comment_visible == true`).

## Simulation & 3-Part Fault-Containment Proofs

Simulated via `quint run --backend=rust` (status: `simulated`):

```bash
quint run --backend=rust --seed=0x23 --max-samples=2000 --max-steps=30 \
  --invariant=inv_all models/principal_authority/principal_authority.qnt
```

| Failure Mode | Fault | Broken Invariant | Routing Guard |
| :--- | :--- | :--- | :--- |
| `review_bot_approves` | Reviewer bot posts `APPROVED` review satisfying human approval slot | `inv_human_sovereignty` | Reviewer bot restricted to `post_review_check`; merge requires `human_approved` |
| `arm_auto_merge_non_main` | Arming auto-merge on a stacked PR whose `base != main` | `inv_auto_merge_pointer_base_only` | Auto-merge pointer guard requires `base == main` and at most one armed PR per repo |
| `cross_boundary_review` | Foreign principal in `boundary_b` posts a review on `repo_a` (`boundary_a`) | `inv_trust_boundary_isolation` | Principal authority check requires `principal_boundary(actor) == repo_boundary(repo)` |
| `check_run_only_review` | Reviewer bot posts check-run-only `tau / review` with no visible `COMMENT` PR review | `inv_review_visibility` | `three_principal` requires exact-head visible `COMMENT` PR review alongside `tau / review` Check Run |
