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

1. **Independent Reviewer Context:** Never rely on the authoring agent session as the sole reviewer (avoids *agreeableness bias*). Run review in a fresh, independent context (or different model) inspecting the **live PR body**, **all PR comments**, **any diff changes since the last review**, and the driving ADR/spec cold. Submit the review as a GitHub review from the shared reviewer App, never from the PR author's account, at the head SHA (`commit_id`), with the reviewer named on the body's first line (`Reviewer: <model>`). The review's state is the verdict: `APPROVE`, or `REQUEST_CHANGES` while any Blocker stands. The `main` ruleset requires one current approval, green required checks and resolved threads. GitHub dismisses an approval when the PR's diff changes and keeps it across a rebase that leaves the diff unchanged.
2. **Deterministic Gates First:** Do not spend review attention on formatting, imports, types, or secrets. Those belong in `lefthook` and CI.
3. **Two-Axis Review:**
   - **Axis 1 — Spec & Intent Alignment:** Does the diff deliver the stated outcome without unsolicited scope expansion? Are stack layers properly scoped (≤200–300 lines of logic, refactoring separated from features)?
   - **Axis 2 — Standards & Deep Correctness:** Verify hexagonal boundaries, audit the PR's **Defenses** section (cut any unrequested catch, guard, default, optional, or fallback), check deep-module cohesion, verify Red→Green evidence, and check the public-repo boundary (`tau` must never leak `theta`/`psi`/`ops` or secrets).
4. **High-Precision Findings Only:**
   - Every finding cites `path:line`, names the concrete failure mode or violated invariant, and is ranked strictly as **Blocker** (must fix before merge) or **Note** (informational).
   - Drop style nitpicks and speculative refactors—low-precision noise degrades trust.
5. **Human-on-the-Loop Escalation:** Escalate architectural trade-offs, irreversible changes, and unresolved blockers to the human owner.
6. **Corrective Actions for Misses:** When a review catches a recurring mechanical bug class, convert it into a lint, boundary, or `ast-grep` rule in a follow-up layer.
