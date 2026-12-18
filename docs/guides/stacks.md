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

## Stack Hygiene Rule

- **Every PR is either standalone (`base=<default>`) or a real `gh stack`** (verified with `gh stack view`).
- **Never merge a branch into a branch.** Always rebase or restack onto the base branch.
- **Rebasing is normal and desirable.** Rewriting unmerged local or stacked branches with `git rebase` keeps history linear and lets peeled commits drop out cleanly.

## Spike-Trunk Peel Procedure

**Mental model:** Trunk is a tree; peels sit under it.

1. **Extract a peel** from `trunk` onto `<default>` (or onto the previous peel when stacking):
   ```sh
   git switch -c peel-x <default>
   git restore --source=trunk -- <paths>   # or -p for hunk-level extraction
   git commit -m "feat(scope): ..."
   ```
   Stacked peels chain by using the previous peel (`peel-1`) as the base for `peel-2`.

2. **Re-base trunk** onto the new peel so trunk's tree is unchanged and only the remaining unpeeled diff sits above `peel-x`:
   ```sh
   git switch trunk
   git reset --soft peel-x
   git commit -m "wip: remaining spike"
   ```

3. **Apply a review fix** by editing in `trunk` first, then restoring those paths onto the peel:
   ```sh
   # make fix in trunk and commit
   git switch peel-x
   git restore --source=trunk -- <paths>
   git commit --amend --no-edit
   ```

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
