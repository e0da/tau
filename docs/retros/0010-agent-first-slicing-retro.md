---
id: retro-0010-agent-first-slicing
kind: retro
status: active
title: Design-First Slicing, Stacks Merged as Units, and Questions Checked Against What Is Settled
applies_to: cross-runtime
depends_on:
  - guide-git-and-github
  - guide-model-to-ship
---

# Retro 0010: Design-First Slicing, Stacks Merged as Units, and Questions Checked Against What Is Settled

> Terms updated by TEP-3 (#209): hill-climb → corrective action.

The cross-runtime lessons from a session grooming feature work into tickets in a private repo. The repo-specific misses and their gates live in that repo's own retro; these rows hold only what applies to any agent planning work.

## What Worked

- Checking a groomed plan's cited code against the current main branch, not only at the commit it was frozen at, before calling it sound.
- Reading the recorded decisions before pressing a question: one decision already answered most of it.

## Misses Converted into Durable Gates (Corrective Actions)

| Miss | Scope | Durable Gate / Follow-Up |
| :--- | :--- | :--- |
| Sliced work by human cost: merged slices to save a PR and a review round, split by size and risk, and rationed quality by who uses a screen. Pretraining carries a bias toward human-paced development; agent-driven work is different | `cross-runtime` | In the private harness: a slicing rule, design first and cost after. None in tau yet; rule to adopt below |
| Treated PR count, merge order and "A must merge before B starts" as costs. With stacked PRs, dependencies are a graph the tooling tracks: B stacks on A, A merges once it passes its review gate, never held for B, and merging any PR lands everything below it while the rest restack | `cross-runtime` | Rule to adopt in `git-and-github.md` |
| Asked which of two pieces matters more to the people who will see it, though the work ships whole behind one flag and turns on as a unit | `cross-runtime` | Rule to adopt: when a release is gated as a unit, order serves build and review only, and no question weighs one piece's user impact against another's |
| A ticket body never named its layer (backend, UI, admin) or the sibling tickets building the other layers, so its reader couldn't tell what it delivered | `cross-runtime` | In the private harness: a drafting rule. Queued: a check that fails a ticket draft with no layer line |

## Queued Follow-Ups

1. **Slicing rule in `model-to-ship.md`:** slice along the design's real boundaries, one design unit a reviewer reads in one pass per PR, reusable components first; estimate after slicing and raise cost or scope only if the design looks too costly on reflection.
2. **Stack rule in `git-and-github.md`:** never hold dependent work for a merge; stack it, and restack after any merge below. A project runs as its own trunk: a short stack that merges into main from the bottom while work continues on top. Bring one PR to ready before opening the next, and merge each downstack PR as soon as it passes its review gate (not at will), to carry as little unmerged code as possible.
   > **Annotation (2026-12-16, #492):** "restack after any merge below" is superseded for GitHub native stacks—the stack service rebases and retargets upstack PRs automatically; agents sync their local copy only and never restack or push after a merge below. See [docs/guides/stacks.md](../guides/stacks.md).
3. **Question rule in `model-to-ship.md`:** before raising a planning question, check it against recorded decisions and the release model. When a release is gated as a unit, order serves build and review only, and no question weighs one piece's user impact against another's.
