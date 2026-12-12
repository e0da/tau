---
id: model-0008-waits
kind: model
status: active
title: Formal Model of Operational Waits
applies_to: repo
depends_on:
  - guide-model-to-ship
  - tep-0001
  - tep-0346
evidence:
  - py/tests/test_waits_model.py
---

# Formal Model of Operational Waits

A lane enters `waiting(on)` when it has an open edge to the actor or system
that can satisfy its dependency. An edge identifies the waiter, target, and
dependency. For review, the dependency identifies the request and the claim at
the relevant PR head.

## Record and projection

The source of truth is the append-only CloudEvents JSONL record in TEP-0001's
`ops/date=/host=/` partitions. DuckDB queries that record to reconstruct the
graph. A live transport may deliver copies or trigger reevaluation. Given the
same recorded facts and evaluation time, replay produces the same graph and
findings regardless of transport delivery.

Lanes declare `waiting_on` through wait-open and wait-close events. The
reconciler can infer an edge from a correlated, outstanding request even when
the lane omitted its declaration. Both sources use the same dependency
identity. When both describe one edge, it appears once with the declaration
and its observed evidence. Completion removes the inferred edge. A declaration
remains open until its matching close is recorded, so a completed claim can
expose a redundant declaration.

## Findings

Evaluate structural findings at the first consistent observation, including
at age zero.

- **I1, idle-peer stall.** An open wait targets a peer observed idle whose
  queue is known to lack that request. Missing or stale presence and
  incomplete queue evidence are unknown.
- **I2, redundant wait.** The required claim already holds for the current
  head. A restack that preserves the patch can carry its review claim.

When structural evidence cannot decide the wait, flag unresolved peer waits
at 5 minutes and unresolved external-system waits at 15 minutes. These
timeouts report age, independently of any diagnosis about the target.
Human waits count toward queue depth and have neither an idle-peer finding
nor a fallback timeout.

## Executable scope

The model exhaustively explores two authors, one serial reviewer, and at most
one outstanding request per author. Authors can request review with or without
a declaration. A reviewer can take any queued request and finish the active
one. A successful review satisfies its claim. Between requests, equivalent
restacks leave the modeled claim unchanged and a changed patch invalidates it.
The human and external-system targets appear in timeout boundary tests.

In the healthy graph every reachable state has a path to close its waits.
When new arrivals cease, weak fairness of take and finish lets the reviewer
drain the queue. The reachability check establishes the existence of a
settling path. Live scheduler fairness is an assumption.

A seeded lost request leaves a declared edge without a path to completion.
When the reviewer reaches idle, I1 exposes it immediately. Exhaustive checks
also cover healthy and busy states, declaration and inference overlap, and a
seeded readiness bypass that opens a redundant wait. Focused boundary cases
cover missing or stale evidence and both fallback deadlines. Run the proof
with `mise run model:check`.
