---
id: model-0009-github-sensor
kind: model
status: draft
title: Formal Model of the GitHub Sensor and the Claude Harness Hook on the Bus
applies_to: repo
depends_on:
  - adr-0003
  - guide-model-to-ship
  - model-0006-agent-mail
  - model-0007-bus
evidence:
  - py/tests/test_github_sensor_model.py
---

# Formal Model: GitHub Sensor and Harness Hook

The Stage 2 model for the Claude-side part of #464. A sensor turns changes on GitHub into bus events. A harness hook injects a member's undrained events into the agent's turn and fails open. Verified by an exhaustive explicit-state search, with each invariant holding and a seeded defect producing a counterexample, in `py/tests/test_github_sensor_model.py` (`mise run model:check`).

Term (provisional, pending the vocabulary owner and the maintainer): **inbox summary**, what the hook injects. #464 calls it a digest, but GLOSSARY defines digest as the hash of exact bytes.

## Why level-triggered

`gh event listen` gives thin events for pull requests only. It doesn't replay events missed during a disconnect, and its subscriptions expire. An event is therefore only a wake-up. Correctness comes from a reconcile, a full read of GitHub's current state, after every reattach and on a fixed interval. The reconcile is also the only source for issues, which have no event stream. This is model-0006's "level, not edge" rule, applied to GitHub.

## State space

- **GitHub:** one watched object with a version (a pull request's head), changed at most twice.
- **Sensor:** the stream is attached or not, and can disconnect once. Events published while the stream is down are lost. The cache holds a version. Each published event is an (event id, version) pair.
- **Member:** delivered events arrive in any order. The member dedupes on a key and records the versions injected into the agent's turn.
- **Agent:** works on a head and remembers the newest head it was told about. The hook's bus read can fail once.

## Invariants

1. **No lost change.** From every reachable state, a state where the cache matches GitHub is reachable. The interval reconcile alone is enough; the reconcile on attach only cuts latency. *Seeded defect:* with edge events only, a change during a disconnect is never seen.
2. **At most once per member.** No version is injected twice, even when the reconcile republishes it under a new event id. *Seeded defect:* deduping on event id.
3. **Never acts on a stale head.** The agent never works on an older head than one it has been told about, even when a late edge event arrives after a reconcile. *Seeded defect:* the last delivered head wins.
4. **Hooks fail open.** A failed bus read never blocks the turn. *Seeded defect:* failing closed leaves the agent stuck.
5. **No private data on a public topic.** Visibility has three values: private, public and unknown (unstamped). Only a known-public event reaches a public topic. A private event goes to a private topic, and an unknown visibility is refused, never published. *Seeded defects:* unstamped events go to the public topic, and an unknown visibility defaults to public. This is a routing rule rather than a protocol, so it is checked as a function, not by search.

## Scope

One object, two changes, one disconnect, one hook fault and five published events. Invariant 1 is "can still catch up" (AG EF): it assumes the interval tick eventually fires. The freshness bound (the reconcile interval) and the GraphQL budget are deployment parameters, not modelled. When the implementation lands, it will be checked against these invariants with Hypothesis stateful tests and shared fake and real conformance cases for the GitHub and bus ports.
