---
id: guide-stacks
kind: guide
status: active
title: Spike-Trunk Peel Procedure and Stack Hygiene
applies_to: repo
depends_on:
  - guide-git-and-github
---

# Spike-Trunk Peel Procedure & Stack Hygiene

A **spike trunk** holds an end-to-end feature in one working tree while shippable PRs are **peeled** off underneath it as standalone PRs or a real `gh stack`.

## Operating Model

For a feature delivered behind a feature flag, **peeling drives issue tracking**, not the other way around:

1. **Spike is the trunk.** Build the whole feature as correctly as possible behind its feature flag inside the spike trunk, optimizing for the order that best supports building, verifying, and burning down ROI fastest rather than gating on legacy pre-groomed tickets. Merging is a parallel concern: deliver as you verify, and refine or regress misses as you iterate while gathering real feedback on estimates and velocity from the burndown.
2. **No up-front ticket grooming.** For projects run on the spike-trunk model, build from the spec inside the spike trunk and clarify open questions as the spike's fidelity improves through testing, peeling, and iterating instead of trying to resolve every granular ticket up front. This replaces up-front spec-to-tickets grooming.
3. **Peeling drives issue tracking.**
   - The **project** holds the top-level vision.
   - Each cycle carries **one remaining-balance (carry) issue** tracking estimated remaining work and gap estimates. Pre-existing granular per-feature tickets are legacy artifacts, not gates.
   - **Peel-time user story:** Peeling to a draft PR is the point where you decide what is being peeled, who it is for, what it does, and why, expressed as one user story: `As a <who>, I can <what>, so that <why>.` The PR is cut around that story.
   - **Retrospective mergeability optimization:** Cutting around the story at peel time gives deliberate control over PR size rather than optimizing cuts to accelerate upstack work—mergeability is optimized retrospectively while peeling.
   - **Issue craft at the peel:** Granular tracker issues are written *at the peel* from the peel's user story (not pre-groomed before building), giving tight control over issue craft and review and cleaner story-point and velocity measurement over time. This supersedes earlier guidance to peel onto pre-existing tracker tickets.

## Continuous Loop & Prioritization

While merges land in parallel, repeat three questions directly against the spike trunk's diff and the current tail stack:

1. **Can we peel anything?**
2. **What should we thicken?**
3. **Where in the tail stack does this go?**

Choose what to thicken or peel next using two prioritization axes:

- **Risk × blast-radius matrix:** Surface high-risk or wide-blast-radius assumptions early so verification pays down uncertainty first.
- **Unlock cone:** Prefer pieces that unblock the largest amount of downstream work.

## Tail-Pressure Band & Pinned Drafts

Maintain a healthy envelope of small, reviewable PRs in flight per project:

- **Tail-pressure band (`2–6`, target `5`):** Keep **2 to 6** ready-for-review (non-draft) peeled PRs per project in the tail stack; **5** is a good target.
  - **Below 2 (`< 2`):** Peeling to get back to 2 or more ready-for-review PRs is the priority.
  - **In band (`2–6`):** Healthy tail pressure; balance thickening and peeling.
  - **Above 6 (`> 6`):** Adding more ready-for-review PRs is not a priority (the count may exceed 6 when there is review slack and reviews are flowing).
- **Pinned drafts:** A peeled PR intentionally kept in draft, explicitly marked in its body with `Pinned draft: <reason>`, living **above the tail pressure zone**.
  - **Excluded from count:** Pinned drafts do not count toward the `2–6` ready-for-review tail-pressure band.
  - **Never re-ask:** Agents must not repeatedly ask whether a pinned draft can leave draft.
  - **Uncapped for now:** There is no cap on peeling to pinned drafts. The expected benefit is better proposed draft PRs that require less effort to verify and fix before publishing and merging. **Risk to watch in retros:** too much under-informed stacked work done in advance.
- **Watch reporting:** PR watch loops report each project's ready-for-review tail count against the `2–6` band, excluding pinned drafts.

## Review Check

When reviewing or coordinating next-work recommendations on a spike-trunk project:

- **Fails review:** A recommendation that treats grooming a legacy granular ticket as a gate to peeling.
- **Passes review:** A recommendation that answers the continuous loop's questions directly from the spike trunk's diff and current tail-pressure band.

## Stack Hygiene Rule

- **Every PR is either standalone (`base=<default>`) or a real `gh stack`** (verified with `gh stack view`).
- **Never merge a branch into a branch.** Always rebase or restack onto the base branch.
- **Rebasing is normal and desirable.** Rewriting unmerged local or stacked branches with `git rebase` keeps history linear and lets peeled commits drop out cleanly.

## Spike-Trunk Peel Procedure

**Mental model:** Trunk is a tree; peels sit under it.

1. **Extract a peel** from `trunk` onto `<default>` (or onto the previous peel when stacking):

   ```sh
   git switch -c peel-x <default>
   git restore --staged --worktree --source=trunk -- <paths>   # or -p for hunk-level extraction
   git commit -m "feat(scope): ..."
   ```

   Stacked peels chain by using the previous peel (`peel-1`) as the base for `peel-2`.

2. **Re-base trunk** onto the new peel so trunk's tree is unchanged and only the remaining unpeeled diff sits above `peel-x`:

   ```sh
   git switch trunk
   git reset --soft peel-x
   git commit -m "wip: remaining spike"
   ```

3. **Apply a review fix** by editing in `trunk` first, then restoring those paths onto the peel and recording a new commit. Keep the original revision and each fix available for regression investigation.

   ```sh
   # make fix in trunk and commit
   git switch peel-x
   git restore --staged --worktree --source=trunk -- <paths>
   git commit -m "fix(scope): describe the review fix"
   ```

   The `tau git peel fix` helper applies only differences in the selected paths. If there are none, including when a deletion was already applied, it reports that and returns to the spike trunk.

4. **Sync after any merge** (single PR or squashed stack) with `rerere` enabled:

   ```sh
   git -c rerere.enabled=true rebase --onto <default> <top-merged-peel> trunk
   ```

## CLI Frontend & `git-<foo>` Wrapper Pattern

Use `tau git peel` (or the thin `git-peel` wrapper, invocable as `git peel`) to run the procedure:

```sh
tau git peel new <peel-branch> --trunk <trunk> --base <default> -- <paths...>
tau git peel fix <peel-branch> --trunk <trunk> -- <paths...>
tau git peel sync <top-merged-peel> --trunk <trunk> --base <default>
tau git peel status --trunk <trunk> --base <default>
```

**Wrapper pattern:** Every `git-<foo>` executable in `tau` is a thin wrapper that delegates directly to `tau git <foo>` (e.g., `git-peel` → `tau git peel`). All logic lives in `tau.domain`, `tau.app.git`, and `tau.adapters.git`.
