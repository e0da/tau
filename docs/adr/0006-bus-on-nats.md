---
id: adr-0006
kind: adr
status: accepted
title: The Bus Runs on NATS JetStream, Hub on an Always-On Host, Leaf Node per Machine
applies_to: repo
depends_on:
  - adr-0003
  - adr-0005
  - model-0007-bus
---

# ADR-0006: The Bus Runs on NATS JetStream

## Decision

tau's bus (publish/subscribe, tracked state, triggers; agent mail is one use) uses NATS JetStream as its only transport. A hub runs on an always-on host; every other machine runs a leaf node that dials out to it, with its own JetStream domain. Clients only ever talk to their own machine's leaf. Tracked state is a JetStream key-value store written with compare-and-set. tau owns what NATS does not: addressing agents by host and Rex block (labels as readable names), subscriber-side dedupe, single-owner state writes, trigger guards (hop limit, one run at a time, timeout, body on stdin), the CLI and harness hooks, and the formal model (model-0007).

## Alternatives rejected

- **ssh per publish, files as inboxes:** needed a hand-built outbox, dedupe, state reconciliation and offline queueing, and lets one host run commands on another.
- **A custom persistent socket:** reimplements framing, acks, reconnect, backpressure and auth: the core of a broker.
- **MQTT:** retained values but no history, no compare-and-set.
- **Several drivers side by side:** parallel code paths for no benefit once one transport is proven.

## Evidence

Probed against a real hub from two leaves: a leaf keeps publishing and writing key-value state while the hub is stopped, and the hub catches up on reconnect (about 40 s, the leaf's reconnect backoff); nats-py supports key-value watch and compare-and-set. Two independent audits (one per model family) recommended NATS over the hand-built design.

## Consequences

- One more service to run, on an always-on host, and one per machine as a leaf; each is a single static binary.
- Polling (ADR-0005) remains for listeners reading their local leaf: a push wakes, the stored stream stays the truth.
- Credentials are NATS users (nkeys before production use); nothing is reachable off the tailnet.
