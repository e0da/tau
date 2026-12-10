---
id: retro-0009-review-reads-and-polling
kind: retro
status: active
title: Whole Review Reads, Polling That Fails Loudly, and Force Flags on Sync
applies_to: cross-runtime
depends_on:
  - workflow-pr-review
  - workflow-git-and-github
---

# Retro 0009: Whole Review Reads, Polling That Fails Loudly, and Force Flags on Sync

> Written before the glossary renames: *hill-climb* here is now *corrective action* (see GLOSSARY.md).

The cross-runtime lessons from a session that took a two-PR stack through review and a merge queue in a private repo. The repo-specific misses and their gates live in that repo's own retro; these rows hold only what applies to any agent working on any PR.

## What Worked

- Reading each failing CI job's own error before naming a cause: every shard failed on one error, and one root cause explained it.
- Mutation-checking a reviewer's "this branch is untested" note: removing the branch turned both new tests red.
- Stopping before a script whose first step would overwrite unpushed local work, and saying why, instead of running it and recovering afterwards.

## Misses Converted into Durable Gates (Hill-Climbed)

| Miss | Scope | Durable Gate / Follow-Up |
| :--- | :--- | :--- |
| Read a PR's review state narrowed by reviewer and by "since my last look", and missed a newer blocking review from a bot | `cross-runtime` | In the private harness: a script that prints every review, unresolved thread, comment and unpassed check, and refuses to truncate. None in tau yet: `tau pr` has no whole-state read |
| A poll loop asked the CLI for a field it doesn't have, discarded stderr, and treated the empty answer as "not yet", so it could never fire | `cross-runtime` | None landed. Rule to adopt: a watcher exits non-zero on a failed query, never maps an error to "keep waiting", and prints its first result before sleeping |
| Passed `--force` to a sync command while the branch had unpushed commits; the sync replaced them with the remote's | `cross-runtime` | None landed. Rule to adopt: never force a sync or fetch-and-reset over unpushed commits; take a backup ref first |

## Queued Follow-Ups

1. **`tau pr` whole-state read:** a verb that prints every review, unresolved thread, comment and unpassed check for a PR, and errors rather than truncate, so agents never assemble a PR's state from narrowed queries.
2. **Watcher rule:** add the poll-loop rule above to `AGENTS.md` Hard Guardrails, or ship a `tau` wait helper that fails loudly.
3. **Sync guard:** decide whether `tau` stack tooling refuses `--force` when the branch has unpushed commits.
