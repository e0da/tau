---
id: retro-0004-pr-handoff-gates-miss
kind: retro
status: active
title: PR Handoff Gates Miss Retrospective (ADR-0004 Non-Draft PR Without Evidence or Review)
applies_to: repo
depends_on:
  - adr-0004
  - workflow-git-and-github
  - workflow-pr-review
  - workflow-model-to-ship
---

# Retro 0004: PR Handoff Gates Miss (PR #48 / ADR-0004)

> Terms updated by TEP-0003 (#209): receipts → evidence, review receipt → review, `docs/adr/` → `docs/adrs/`.

## What Happened

When opening PR #48 (`docs/adrs/0004-mcp-adoption-criteria.md`), the agent correctly used an isolated `wt` worktree off `~/src/agents/tau` and ran `mise run check`, but skipped the PR handoff gates defined in `docs/workflows/git-and-github.md` and `docs/workflows/pr-review.md`:

1. Opened PR #48 directly as **Ready for Review** (`gh pr create`) instead of **Draft** (`--draft` / `gh stack submit --auto`).
2. Omitted the `.github/PULL_REQUEST_TEMPLATE.md` sections (Summary, Verification, Defenses, Principles Cited).
3. Handed off without watching CI (`gh pr checks 48 --watch`).
4. Skipped the independent cold Two-Axis Review before marking the PR ready.

After the user flagged the miss, PR #48 was converted back to Draft, updated with the template's evidence, verified green in CI, reviewed by a cold independent subagent (`APPROVE` review posted), marked ready, merged, and its worktree torn down.

## Root Cause

- The agent read `docs/workflows/worktrees.md` before creating the worktree, but did **not** read `docs/workflows/git-and-github.md` or `docs/workflows/pr-review.md` before opening the PR.
- Small, docs-only PRs create a temptation to shortcut the full Draft → Evidence → CI → Independent Review → Ready sequence unless mechanically gated.

## Misses, Landed Gates, and Queued Follow-Ups

| Miss | Scope | Status / Gate |
| :--- | :--- | :--- |
| Opened non-draft PR without the template's evidence, CI watch, or cold review | `repo` | **Remediated on PR #48**; persisted in `retro-0004` and enforced on this PR. |
| PR template evidence and the independent review are doc-only rules until `pr:merge` | `repo` | **Queued follow-up:** Add a CI workflow or `mise` gate that checks the PR body's evidence headings (`.github/PULL_REQUEST_TEMPLATE.md`) on non-draft PRs so missing evidence fails deterministically in CI. |
