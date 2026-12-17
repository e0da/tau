---
id: guide-stacks
kind: guide
status: active
title: Stacked PRs, Spike and Peel, and Stack Operations
applies_to: repo
depends_on:
  - guide-git-and-github
  - guide-pr-review
---

# Stacked PRs and Spike and Peel

Every agent reads the light stack rules in [AGENTS.md](../../AGENTS.md#stacks). Canonical definitions live in [GLOSSARY.md](../../GLOSSARY.md). This guide covers coordination (how to plan, peel, and pick the merge point) and integration (commands, squash merges, failure modes, and mixed-tool teams).

## Coordinator

### Facts and Sources

- **Server-side stack model:** GitHub native stacks track stacks server-side (REST endpoints, `stack` webhook object, read-only GraphQL `stack` fields). Each stacked PR targets the branch of the PR below it; the bottom PR targets trunk ([GitHub: About stacked PRs](https://docs.github.com/en/pull-requests/get-started/about-stacked-prs)). Local `gh-stack` state lives in `<git-common-dir>/gh-stack` and is shared across worktrees ([github/gh-stack](https://github.com/github/gh-stack)).
- **Automatic restacking on merge:** When a downstack PR merges in a GitHub native stack, GitHub automatically rebases the remaining branches so the next PR targets the default base branch, and keeps upstack PRs open and retargeted ([GitHub: About stacked PRs](https://docs.github.com/en/pull-requests/get-started/about-stacked-prs)). Merging any PR merges everything at and below it, bottom-up only, with merge, squash, or rebase.
- **Merge queue awareness:** GitHub native stacks are merge-queue aware: stacked PRs stay together in the queue, and ejecting one removes upstack PRs ([GitHub: Troubleshooting stacked PRs](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-stacked-pull-requests)).
- **Sizing and ordering:** Plan the stack before writing code. Target **≤200–300 logic lines per branch** (excluding lockfiles, generated files, and docs). Separate structural refactoring from new features. Order foundational, urgent, small, or risky changes downstack so they can merge first ([Graphite: How to structure your stacks](https://graphite.com/docs/how-to-structure-your-stacks); [GitHub: Roll out stacked PRs](https://docs.github.com/en/pull-requests/tutorials/roll-out-stacked-prs)). Holding dependent work means stacking it rather than waiting.
- **Reviews and approvals:** Fix review findings as a new commit on the branch or a new PR on top; never amend a reviewed branch. GitHub dismisses a stacked PR's approval when its base moves, even when the patch is unchanged. After a local restack, run `mise run pr:sync <n>`: for each branch whose `git patch-id --verbatim` matches the approved head, it re-approves as the review App (never across a later change request). `pr:ready` and `pr:merge` run this step automatically.

### Spike and Peel

1. **Start a spike:** Open a branch off trunk holding the whole feature end to end, rough—starting as a walking skeleton. Keep and stabilize the spike rather than throwing it away.
2. **Peel ready pieces:** As a piece of the spike reaches reviewable quality and stands alone, peel it into a stacked PR off trunk (or onto the top of the current peeled stack).
3. **Rebase the spike:** After a peel merges (or onto the peeled stack's tip), rebase the spike so the peeled commits drop out. Repeat until the spike is empty.

### Choosing the Merge Point

- The **merge point** is the highest stacked PR whose entire downstack is reviewed, green, QA'd, and shippable.
- After each stack event (push, review, check finished, merge), re-choose the merge point.
- Tell the maintainer **only if the merge point moved**.
- Only the maintainer sets **auto-merge**, and only on the merge point; everything at and below it merges together.

## Integrator

### Commands (`gh stack` and `git`)

Use non-interactive flags when driven by agents ([GitHub: Stacked PRs CLI commands](https://docs.github.com/en/pull-requests/reference/stacked-prs-cli-commands)):

```sh
# Create, extend, inspect, and submit
gh stack init <branch-1>               # start a stack from trunk
gh stack add <branch-2>                # add a dependent branch on top
gh stack view --json                   # inspect stack state
gh stack submit --auto                 # push branches and open draft PRs
gh stack link <b1> <b2> --base main    # register externally managed branches

# Reorder, split, or restructure mid-stack
gh stack modify

# Restack after local mid-stack edits (never after a merge below)
gh stack rebase
gh stack push
mise run pr:sync <top-pr>

# Sync local copy after a merge below
gh stack sync --prune
```

To **peel** a piece from a spike into a new stacked PR:

```sh
git checkout -b <peel-branch> main     # or off the current peeled stack's tip
git cherry-pick <commit-range>         # lift the ready piece
gh stack link <peel-branch> --base main
```

To **rebase the spike** after a peel merges with a standard merge/rebase:

```sh
git fetch origin main
git rebase origin/main <spike-branch>  # peeled commits drop out
```

### Squash-Merge Handling

`e0da/tau` uses squash-merge. After a peel squash-merges into trunk, the spike's original commits no longer match trunk by patch-id, so a plain `git rebase origin/main` will hit false conflicts on the peeled region.

Rebase only the commits after the peeled piece:

```sh
git fetch origin main
git rebase --onto origin/main <peeled-tip> <spike-branch>
```

If a conflict still touches the peeled region, take trunk's side (`git checkout --ours` during rebase).

### Documented Failure Modes

**GitHub native stacks** ([GitHub: Troubleshooting stacked PRs](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-stacked-pull-requests)):

- **Closed middle PR:** Closing a middle PR blocks every PR above it.
- **Non-linear history:** Merge commits inside a stacked branch block merge; fix with `gh stack rebase` + `gh stack push` or GitHub's "Rebase stack" button.
- **Partial merge failures:** If a multi-PR merge fails partway, already-landed downstack PRs remain landed.
- **Unsupported environments:** Cross-fork stacks and GitHub Desktop are not supported.

**Graphite (`gt`)** ([Graphite: Merge pull requests](https://graphite.com/docs/merge-pull-requests); [Graphite: Troubleshooting](https://graphite.com/docs/troubleshooting); [Graphite: Sync with a remote repo](https://graphite.com/docs/sync-with-a-remote-repo)):

- **Background `git fetch`:** An IDE running background fetches defeats `--force-with-lease`.
- **Merging in GitHub UI:** Skips Graphite's upstack rebase (`graphite-base/*` retargeting does not run).
- **Squash false conflicts:** Squash/rebase merges downstack cause false conflicts upstack until rebased.
- **Dismiss stale approvals:** GitHub's "dismiss stale approvals on push" rule blocks Graphite UI stack merges.
- **Multiple worktrees:** `gt sync` does not update branches checked out in other worktrees; run `gt sync` there too.
- **Force flags:** `gt get -f` overwrites local branches with remote; `gt sync -f` skips confirmation before overwriting or deleting.
- **Metadata recovery:** Recover corrupted local metadata with `gt untrack` / `gt track` or `gt init --reset`.

### Mixed-Tool Teams (`gh stack` + Graphite `gt`)

Neither vendor documents interoperability between GitHub native stacks and Graphite ([Graphite: Collaborate on a stack](https://graphite.com/docs/collaborate-on-a-stack); [github/gh-stack](https://github.com/github/gh-stack)).

- **Safe pattern:** When a Graphite user builds on a `gh stack` owner's stack, use `gt get` (which freezes non-authored branches by default) and build on top only. Do not unfreeze or `gt track` and restack+submit the owner's branches: both tools push with `--force-with-lease`, which prevents blind overwrites but not two tools rebasing the same branches in turn.
- **Registering a `gt` stack in GitHub:** `gh stack link <bottom>..<top>` keeps no local state and registers existing branches as a GitHub native stack so GitHub's native stack UI displays them.
- **Avoid mixing merge engines:** Do not run Graphite's stack merge and GitHub's native merge queue or auto-merge on the same stack.
