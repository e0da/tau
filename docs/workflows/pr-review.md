---
id: workflow-pr-review
kind: workflow
status: active
title: AI-Driven Pull Request Review Standard
applies_to: repo
depends_on:
  - workflow-git-and-github
  - standard-defensive-code
  - standard-testing-and-ci
---

# AI-Driven PR Review Standard

Deterministic gates catch mechanical errors; AI review catches intent drift, boundary erosion, and logic bugs.

## Core Rules

1. **Independent Reviewer Context:** Never rely on the authoring agent session as the sole reviewer (avoids *agreeableness bias*). Run review in a fresh, independent context (or different model) inspecting the **live PR body**, **all PR comments**, **any diff changes since the last review**, and the driving ADR/spec cold. Stamp the reviewed `headRefOid` SHA in the Review Receipt (`mise run pr:merge` rejects empty PR bodies and stale receipts). After a rebase, the newest receipt still counts only if the PR's diff (`git diff --binary --full-index` from its merge-base) is byte-identical to the diff the receipt reviewed; any other change, whitespace included, needs a new review.
2. **Deterministic Gates First:** Do not spend review attention on formatting, imports, types, or secrets. Those belong in `lefthook` and CI.
3. **Two-Axis Review:**
   - **Axis 1 — Spec & Intent Alignment:** Does the diff deliver the stated outcome without unsolicited scope expansion? Are stack layers properly scoped (≤200–300 lines of logic, refactoring separated from features)?
   - **Axis 2 — Standards & Deep Correctness:** Verify hexagonal boundaries, audit the **Defense Receipt** (cut any unrequested catch, guard, default, optional, or fallback), check deep-module cohesion, verify Red→Green evidence, and check the public-repo boundary (`tau` must never contain any overlay's names, internals or secrets; an overlay may supply its own deny-list, since tau can't know those names; the hook is planned, ADR-0001 rule 3).
4. **High-Precision Findings Only:**
   - Every finding cites `path:line`, names the concrete failure mode or violated invariant, and is ranked strictly as **Blocker** (must fix before merge) or **Note** (informational).
   - Drop style nitpicks and speculative refactors—low-precision noise degrades trust.
5. **Human-on-the-Loop Escalation:** Escalate architectural trade-offs, irreversible changes, and unresolved blockers to the human owner.
6. **Hill-Climb Misses:** When a review catches a recurring mechanical bug class, convert it into a lint, boundary, or `ast-grep` rule in a follow-up layer.
