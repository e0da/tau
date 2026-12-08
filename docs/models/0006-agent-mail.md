---
id: model-0006-agent-mail
kind: model
status: active
title: Formal Model of Agent Mail, Steering, and Silent-Stop Freedom
applies_to: repo
depends_on:
  - adr-0003
  - workflow-model-to-ship
evidence:
  - py/tests/test_agent_mail_model.py
---

# Formal Model: Agent Mail

Two coding agents, each in its own harness, message each other through a file mailbox instead of typing into each other's composer. Verified by an exhaustive explicit-state search (invariant holds + seeded-bug counterexample) in `py/tests/test_agent_mail_model.py` (`mise run model:check`).

## State Space

- **Agent:** busy or idle; its listener armed or not; its count of unread files.
- **Mailbox:** one inbox folder per agent. A message is a file, written under a temporary name and renamed into place, and stays until read.
- **Steps:** send (a busy agent writes to the peer's inbox); fire (an armed listener exits, waking or steering its agent, which reads its whole inbox and is left unarmed); re-arm; work (a busy agent's tool step; a firing listener is delivered first, at the tool boundary); go idle (the gate re-arms the listener and refuses while mail is unread); fail open (a crashed or timed-out hook lets the agent go idle unarmed); timeout (an armed listener's heartbeat wakes its idle agent); alarm (an agent sees the peer idle, unarmed, with unread mail and a stale heartbeat, and tells the human).
- **Settled:** every inbox is empty, or the human has been alarmed.

## Invariants

1. **No Silent Stop:** from every reachable state a settled state is reachable; no state leaves mail unread with no agent able to read it and no human told. (Seeded bugs: a one-shot ping instead of a level check misses mail that lands while the listener is re-arming; without the heartbeat timeout, a fail-open hook leaves mail unread forever.)
2. **Steering:** a busy agent never takes a work step while it has unread mail; mail reaches it mid-turn at the next tool boundary, not when it goes idle. (Seeded bug: a listener armed only while idle lets a busy agent work past unread mail.)

## Design Rules (structural, not modelled)

- **Level, not edge:** the listener and the go-idle gate both read the inbox folder; no signal is the source of truth.
- **Re-arm before work:** after reading, an agent arms its listener before its next work step.
- **Hooks are fast paths, the listener is the backstop:** both harnesses' hooks fail open, so a hook can steer or gate but liveness never depends on one.

## Scope

Two agents, at most three messages and at most one fail-open fault in a run (a second simultaneous fault leaves no one to raise the alarm; out of scope). Invariant 1 is "can still settle" (AG EF): it rules out stuck states but assumes a busy agent eventually takes its next step. Atomic rename and a listener that checks the folder, not events, are assumed of the file system adapter. The platform implementation will be checked against these invariants with Hypothesis stateful tests when it lands.
