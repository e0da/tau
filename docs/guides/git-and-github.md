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
- **Restacks keep approvals:** GitHub dismisses a stacked branch's approval when its base moves, even with the same patch. After every restack, run `mise run pr:sync <n>`. For each branch whose own change keeps the same `git patch-id --verbatim`, it re-approves the head as the review App, with a body that links the original review and states both patch-ids. It carries only the review App's approval, and never across a later change request. It exits 0 when every branch was carried or had nothing to carry, 2 when a branch's own change differs from what was approved (it names the branch, both commits and both patch-ids; review that head), and 1 when a branch could not be compared (a git or GitHub failure). A matching patch-id only says the branch's own change is unchanged; it is not evidence about the base or integration. `pr:ready` and `pr:merge` run the same step first, so a forgotten sync costs nothing. It needs `pr.review_token_command` (env `TAU_PR_REVIEW_TOKEN_COMMAND`), a command that prints an installation token for the review App.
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

- **Open with a user story:** Start every PR body with a user story in plain sentence-case boilerplate with bold slot contents — e.g. `As a **code reviewer**, I can **see the three drivers at a glance**, so that **I can map intent to implementation**.` (no ALL CAPS, no bold/italic on the boilerplate; per Connextra/Mike Cohn on the three-part template, NN/g on scanning and bolding meaningful keywords, and PlainLanguage.gov/ISO 24495-1 against all caps for readability and screen readers) — unless a repository template or explicit repo rule forbids it.
- Fill out `.github/PULL_REQUEST_TEMPLATE.md` concisely: Summary (+ stack context/runtime rationale when applicable), Verification (Red → Green), Defenses, and Principles cited.
- **Draft → Ready for Review:** Keep PRs in Draft (`gh stack submit --auto`) until it is ready for merge: the template is filled out, CI checks are green, and the independent cold Two-Axis Review has approved the head as a GitHub review (zero unresolved Blockers). After `gh stack submit --auto` or `gh stack push`, immediately watch CI (`gh pr checks <pr> --watch`) and fix any red checks before handing off. Once green, run `mise run pr:ready <pr>` (which checks GitHub's review decision and the latest run of each check at the head) as the handoff signal for human spot-check or `mise run pr:merge`.
- Verify no secrets, unencrypted `.env` files, work IP, or any overlay's names, internals or secrets appear in the diff before pushing. tau can't know overlay names, so an overlay may supply its own deny-list (ADR-0001 rule 3; the hook is planned).

## Issue label catalog planning

Run `tau repo issue-label plan owner/repo` to compare the versioned [label declaration](../../py/tau/templates/issue-labels.json) with the repository's live catalog. The JSON report lists missing labels, before-and-after metadata updates, exact matches, and unmanaged labels for review. The command reads through the configured GitHub CLI credentials. The plan covers repository label definitions.

Save the plan with `tau repo issue-label plan owner/repo > label-plan.json`. Review it, then run `tau repo issue-label apply label-plan.json`. Apply checks the saved plan against the declared and live labels before any writes. If GitHub rejects a write, earlier changes can remain in place. Generate and review a fresh plan before retrying.

Use `tau repo issue-label sync owner/repo` during bootstrap to provision
the declared catalog directly. An already matching catalog produces no writes.
Tau also runs this command when its definition file changes on `main`, or
when dispatched manually on `main`.

## Issue filing

New TEPs, ADRs, initiatives, projects, concerns, misses, retro proposals, and work items are filed as **one canonical GitHub issue in the owning repository** (never as new files in `docs/teps/` or `docs/adrs/`). Keep public records free of overlay details; an overlay files in its own repository and may cite permitted upstream records.

Choose the GitHub template for the issue's kind, or file from the CLI with:

```sh
tau issue create owner/repo --kind <kind> --title "Record title" --body-file record.md
```

Valid `--kind` values are `tep`, `adr`, `initiative`, `project`, `concern`, `miss`, `retro-proposal`, `bug`, `enhancement`, and `documentation`. Both paths apply the provisioned GitHub label; the issue body is ordinary prose. Open every issue body with a user story in the same format (`As a **<role>**, I can **<capability>**, so that **<benefit>**.` — plain sentence-case boilerplate, bold slot contents, no ALL CAPS), unless a repository template or explicit repo rule forbids it. Use GitHub to change classifications and search with filters such as `is:issue label:adr` or `is:issue label:tep`.

- **Citations:**
  - In **GitHub conversations** (issues, PRs, comments), use shorthand: `TEP #375`, `ADR #438`, `PR #450` within the same repository, or `owner/repo#n` (e.g., `e0da/tau#375`) across repositories.
  - In **versioned docs** (committed specs, guides, models), use direct GitHub URLs so references stay clickable outside GitHub (e.g., `[TEP #375](https://github.com/e0da/tau/issues/375)`).
  - Existing file-backed records (`TEP-0003`, `ADR-0001`) remain valid references to `docs/teps/` and `docs/adrs/` until the historical cutover ([#385](https://github.com/e0da/tau/issues/385)) completes.
- **When to open a PR:** Code, executable rules, schemas, models, specs, and tests live in Git and ship via PRs. Proposals, decisions, and implementation PRs stay independently linkable — never open a PR solely to add a new TEP or ADR markdown file.

### Enable catalog reconciliation in another repository

Add `.github/workflows/issue-label-catalog.yml` with a `workflow_dispatch` trigger
and a `push` trigger on `main` filtered to the workflow file. The job uses
`e0da/tau/.github/actions/issue-label-catalog@TAU_COMMIT` with `contents: read`
and `issues: write`, and runs only on `main`. Pin it to a full Tau commit SHA.
The pin selects the declaration revision. Updating the pin applies that
revision in the caller repository. Run the workflow manually for first-time
setup. Serialize catalog jobs with the `issue-label-catalog` concurrency group.

## Releases & Tags

- Release tags are single annotated, SSH-signed tags (`git tag -s <pkg>/vX.Y.Z`) protected by GitHub Tag Rulesets.
- Never delete or force-repoint a published release tag.
