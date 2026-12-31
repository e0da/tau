---
id: model-0006-agent-mail
kind: model
status: active
title: Formal Model of Agent Mail, Steering, and Lost-Wakeup Freedom
applies_to: repo
depends_on:
  - adr-0003
  - guide-model-to-ship
evidence:
  - py/tests/test_agent_mail_model.py
---

# Formal Model: Agent Mail

Two coding agents, each in its own harness, message each other through the bus/mailbox and a native harness wake/steer bridge instead of typing into each other's terminal composer. Verified by an exhaustive explicit-state search (invariants hold + seeded-bug counterexamples) in `py/tests/test_agent_mail_model.py` (`mise run model:check`).

## State Space

- **Owning-Endpoint Binding:** each member is bound to `(harness, session/thread, owning_endpoint)`. Only the owning endpoint that has the session/thread loaded may accept native `turn/start` or `turn/steer`.
- **Endpoint Status:** `active` (loaded on owning endpoint with an active turn), `idle` (loaded on owning endpoint with no active turn), `notLoaded` (not loaded on the bound endpoint / non-owning daemon), or `unavailable` (unreachable or protocol error). `notLoaded` and `unavailable` are strictly distinct from `idle`.
- **Bridge Phase:** `armed` (watcher armed on the bus inbox), `watcher_exited` (watcher exited on unread mail; harness not yet notified and inbox not yet drained), `harness_notified` (native `turn/start` or `turn/steer` accepted on the owning endpoint; inbox not yet drained), or `unarmed` (inbox drained/ACKed or failed open without watcher).
- **Transitions:**
  - `bus_delivered`: an `active` agent publishes a message into the peer's inbox (`unread + 1`).
  - `watcher_exited`: an `armed` watcher exits when unread mail waits (`armed -> watcher_exited`), leaving `unread` and harness status unchanged.
  - `harness_woken`: from `watcher_exited` when the owning endpoint is `idle`, native `turn/start` wakes the session (`idle -> active`, `watcher_exited -> harness_notified`). Never allowed when `notLoaded` or `unavailable`, and never via cross-daemon resume or default-daemon substitution.
  - `harness_steered`: from `watcher_exited` when the owning endpoint is `active`, native `turn/steer` (guarded by `expectedTurnId`) steers the active turn (`watcher_exited -> harness_notified`). If the active turn completes before steer lands (stale active turn), the status transitions `active -> idle` and the bridge re-reads the frontier and runs `harness_woken`.
  - `inbox_drained`: from `harness_notified`, drains and ACKs the inbox (`unread -> 0`, `harness_notified -> unarmed`).
  - `rearmed`: after `inbox_drained`, an `active` agent re-arms its watcher (`unarmed -> armed`) before its next work step.
  - `work`: an `active` agent takes a tool step; a firing watcher is delivered first at the tool boundary.
  - `go_idle`: the go-idle gate re-arms the watcher and refuses while mail is unread.
  - `fail_open`: a crashed/timed-out hook lets the agent go idle unarmed, or the owning endpoint transitions to `notLoaded` / `unavailable`.
  - `timeout`: an armed watcher's heartbeat wakes its `idle` agent.
  - `alarm`: the bridge raises an operator alarm on `notLoaded` / `unavailable` (leaving mail undrained), or a peer detects a stuck agent (idle unarmed or `notLoaded`/`unavailable` with unread mail) and alerts the human.
- **Settled:** every inbox is empty, or the human has been alarmed.

## Invariants

1. **No Lost Wakeup:** from every reachable state a settled state is reachable; no state leaves mail unread with no agent able to read it and no human told. (Seeded bugs: a one-shot ping instead of a level check misses mail that lands while the watcher is re-arming; without the heartbeat timeout, a fail-open hook leaves mail unread forever.)
2. **Steering:** an `active` agent never takes a work step while it has unread mail; mail reaches it mid-turn at the next tool boundary, not when it goes idle. (Seeded bug: a watcher armed only while idle lets an `active` agent work past unread mail.)
3. **Strict Owning-Endpoint & `notLoaded` Separation:** `notLoaded` and `unavailable` never transition to `turn/start`, and the bridge refuses cross-daemon resume or default-daemon substitution. (Seeded bug: treating `notLoaded` as `idle` or substituting a default daemon illegally wakes a non-owning endpoint.)
4. **Separately Observable Delivery Phases:** `watcher_exited` alone never marks a message drained or the harness woken/steered; `inbox_drained` (ACK) is reachable only after native `harness_woken` or `harness_steered` acceptance. (Seeded bug: collapsing `watcher_exited` into atomic drain/wake loses unread mail if native delivery fails.)

## Design Rules (structural, not modelled)

- **Level, not edge:** the watcher and the go-idle gate both check pending inbox messages; no signal is the source of truth.
- **Re-arm before work:** after draining, an agent arms its watcher before its next work step.
- **Complete receiver evidence:** status reports every retained receiver commitment for the requested member through the position observed at the start of the read. Pending deliveries and commitments belonging to other members are excluded.
- **Native control plane only:** terminal composer injection is forbidden as a wake/steer mechanism and never counts as delivery acceptance.
- **Hooks are fast paths, the watcher is the backstop:** harness hooks fail open, so a hook can steer or gate but liveness never depends on one.

## Scope

Two agents, at most two messages and at most one fault in a run (a second simultaneous fault leaves no one to raise the alarm; out of scope). Invariant 1 is "can still settle" (AG EF): it rules out stuck states but assumes an active agent eventually takes its next step. Atomic delivery and level-checked inbox watching are assumed of the bus adapter.
