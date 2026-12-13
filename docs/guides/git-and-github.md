---
id: guide-git-and-github
kind: guide
status: active
title: Git, Conventional Commits, Stacked PRs, and GitHub Hygiene
applies_to: repo
---

# Git & GitHub Workflow

> Terms updated by TEP-0003 (#209): substrate → runtime.

## Commit Messages & PR Titles (Conventional Commits)

`e0da/tau` uses **squash-merge with PR title as commit title**. Both local commits and PR titles follow Conventional Commits so changelog and SemVer automation stay deterministic:

```text
<type>(<scope>): <imperative summary>
```

- **Types:** `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `ci`, `build`, `chore`
- **Scopes:** package slug (`tau-core`, `vidcut`), workspace (`py`, `rs`), or repo area (`repo`, `adr`, `docs`, `ci`, `schemas`)
- **Breaking changes:** append `!` after scope (`feat(tau-core)!: ...`) or include a `BREAKING CHANGE:` footer.

## Stacked PRs (`gh stack`)

- Plan the stack **before writing code**: foundational/refactoring branches at the bottom, dependent behavior above. Never mix structural refactoring with new features in the same branch.
- **Restacks keep approvals:** GitHub dismisses a stacked branch's approval when its base moves, even with the same patch. After every restack, run `mise run pr:sync <n>`. For each branch whose own change keeps the same `git patch-id --verbatim`, it re-approves the head as the review App, with a body that links the original review and states both patch-ids. It carries only the review App's approval, and never across a later change request. `pr:ready` and `pr:merge` run the same step first, so a forgotten sync costs nothing. It needs `pr.review_token_command` (env `TAU_PR_REVIEW_TOKEN_COMMAND`), a command that prints an installation token for the review App.
- **Fix on top, never amend a reviewed branch:** When a review, test, or requirement check finds a defect in an unmerged branch of a stack, fix it as a new commit on that branch or a new branch on top (before it has been reviewed, an unreviewed branch may be amended). Never amend or rewrite a branch that has a review: it would cost that review again. Never commit knowingly broken work in a lower branch and leave it for a higher one to patch. Restack the branches above with `gh stack rebase`, then `mise run pr:sync <n>`.
- **Review and merge a stack as a unit:** Intermediate branches may be unfinished, so review judges the stack's final result, and the whole stack merges once it is reviewed and green. A restack that only rebases carries the approval (see Approval in [GLOSSARY.md](../../GLOSSARY.md)).
- **Holding means stacking:** When work waits for something else to land, stack it on that work instead of waiting.
- Target **≤200–300 lines of logic per branch** (excluding lockfiles, generated files, and docs).
- Use non-interactive flags when driven by agents:

```sh
gh stack init <branch-1>         # create stack from main
gh stack add <branch-2>          # add dependent branch on top
gh stack view --json             # inspect stack state
gh stack submit --auto           # push all branches and open draft PRs
gh pr edit <num> --title "..." --body-file ...
gh stack merge <top-ready-pr> --yes --squash
gh stack sync --prune            # sync trunk and prune merged local branches
```

## Pull Request Hygiene

- Fill out `.github/PULL_REQUEST_TEMPLATE.md` concisely: Summary (+ stack context/runtime rationale when applicable), Verification (Red → Green), Defenses, and Principles cited.
- **Draft → Ready for Review:** Keep PRs in Draft (`gh stack submit --auto`) until it is ready for merge: the template is filled out, CI checks are green, and the independent cold Two-Axis Review has approved the head as a GitHub review (zero unresolved Blockers). After `gh stack submit --auto` or `gh stack push`, immediately watch CI (`gh pr checks <pr> --watch`) and fix any red checks before handing off. Once green, run `mise run pr:ready <pr>` (which checks GitHub's review decision and the latest run of each check at the head) as the handoff signal for human spot-check or `mise run pr:merge`.
- Verify no secrets, unencrypted `.env` files, work IP, or any overlay's names, internals or secrets appear in the diff before pushing. tau can't know overlay names, so an overlay may supply its own deny-list (ADR-0001 rule 3; the hook is planned).

## Issue label catalog planning

Run `tau repo issue-label plan owner/repo` to compare the versioned [label declaration](../../py/tau/templates/issue-labels.json) with the repository's live catalog. The JSON report lists missing labels, before-and-after metadata updates, exact matches, and unmanaged labels for review. The command reads through the configured GitHub CLI credentials. The plan covers the repository catalog. Issue assignments and historical backfill have their own workflow.

Save the plan with `tau repo issue-label plan owner/repo > label-plan.json`. Review it, then run `tau repo issue-label apply label-plan.json`. Apply checks the saved plan against the declared and live labels before any writes. If GitHub rejects a write, earlier changes can remain in place. Generate and review a fresh plan before retrying.

## Issue filing and label reconciliation

On GitHub, choose the template for the issue's kind. Tau's Markdown templates request the kind label and put the same declaration on the first line as the CLI. Keep that declaration when editing the issue so label sync can recover its kind. The repository must have the declared label provisioned.

File a typed issue in its owning repository with `tau issue create owner/repo --kind adr --title "Decision title" --body-file decision.md`. The command prints the new issue URL. It adds a leading kind marker and the provisioned GitHub label together. The marker occupies the first line, followed by a blank line before the issue text. Supported kinds are `adr`, `bug`, `concern`, `documentation`, `enhancement`, `initiative`, `miss`, `project`, `retro-proposal`, and `tep`.

Use `tau issue sync owner/repo 42 --check` to inspect a single issue. Run it without `--check` to repair a missing kind label while preserving other labels. `triage` means the kind is missing, unknown, or conflicts with an existing kind label. `catalog_drift` means the required label needs catalog plan/apply. Legacy issues enter the backfill from their own reviewed plan.

Tau runs the same sync command on issue creation, edits, reopening, and label additions or removals. Each run reads the current issue and catalog. The Actions result records triage or catalog drift for follow-up.

A daily run at 08:23 UTC recovers missed events for open issues with a kind header. Scheduled and event-driven runs share a concurrency group. GitHub may replace a pending run with a newer one, and later sweeps cover missed issue events. It skips legacy issues without a header and reports failures per issue while continuing the sweep. Run `tau repo issue-label sync owner/repo --check` to preview this recovery, or omit `--check` to run it on demand.

### Enable issue label sync in another repository

Provision its label catalog first. Add the following workflow in the caller repository and replace `TAU_COMMIT` with a full Tau commit SHA containing the action. The action runs Tau's pinned code with the caller's repository and token.

```yaml
name: Issue label sync
on:
  issues:
    types: [opened, edited, reopened, labeled, unlabeled]
  schedule:
    - cron: '23 8 * * *'
concurrency:
  group: issue-label-sync
  cancel-in-progress: false
jobs:
  sync:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      issues: write
    steps:
      - uses: e0da/tau/.github/actions/issue-label-sync@TAU_COMMIT
```

## Releases & Tags

- Release tags are single annotated, SSH-signed tags (`git tag -s <pkg>/vX.Y.Z`) protected by GitHub Tag Rulesets.
- Never delete or force-repoint a published release tag.
