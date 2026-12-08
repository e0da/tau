---
id: spec-bus
kind: spec
status: active
title: Bus Publish/Subscribe and Tracked State Specification
applies_to: py
depends_on:
  - adr-0006
  - model-0006-agent-mail
  - model-0007-bus
evidence:
  - docs/specs/bus.feature
---

# Spec: The Bus

`tau bus` is publish/subscribe for agents and tools across machines, on NATS JetStream (ADR-0006). Every client talks only to its own machine's NATS leaf. Agent mail is one use: a direct message is a publish to the recipient's own topic.

## Endpoints and topics

- **Endpoint:** one subscriber, named by a lowercase UUID its pane host supplies, unique across machines. The pane host is a port (`tau.contracts.pane.PaneHost`: `identity()` and `rename(label)`); the Rex driver (`tau.adapters.pane_rex`) gives the Rex block UUID from `$REX_BLOCK` and labels the block. Another terminal needs only another driver. A pane becomes an endpoint with `tau bus join [--label L]`, which subscribes it to `block.<uuid>` and, with a label, to `label.<L>` and shows the label on the pane through its host. `tau bus leave` removes every subscription of the endpoint. A label already held by another endpoint is refused at join, naming the holder; `leave` releases it.
- **Topic:** a dot-separated NATS subject. `tau bus subscribe <topic>` / `unsubscribe <topic>`; `tau bus subscriptions` lists the endpoint's own. Each subscription is its own durable consumer, created or deleted atomically, so concurrent subscribes never lose one (model-0007 invariant 3).
- **Direct message:** `tau bus send <label-or-block>` publishes to `label.<L>` or `block.<uuid>`. Sending to a label or block with no subscriber on any host fails, naming it. Publishing to any other topic with no subscriber succeeds.

## Messages

- **Envelope:** id (ULID), topic, publisher endpoint, time, hop count, body. `tau bus publish <topic>` reads the body from stdin.
- **Where messages live:** a publish lands in this machine's leaf stream, so it succeeds while the hub is down; the hub's stream sources every leaf's stream; an endpoint is one durable hub consumer filtered to its topics, read through the local leaf's connection.
- **Delivery:** `tau bus drain` prints every message delivered to the endpoint, oldest first, and acknowledges it; `tau bus watch --timeout S` polls the local leaf (ADR-0005) and exits `0` when messages wait, `3` on timeout.
- **At most once per endpoint:** the endpoint records ids it has taken; a redelivered id is acknowledged and skipped (model-0007 invariant 1).
- **Steering and silent-stop freedom:** model-0006 applies per endpoint; hooks (a later layer) inject undrained messages mid-turn and gate going idle.

## Tracked state

- `tau bus set <key> <patch>` applies a JSON Merge Patch (RFC 7396) to the key's current value: an object patch sets the fields it names and removes those set to `null`; any other patch replaces the value. It compare-and-sets on the revision it read, and a stale revision re-reads and re-applies the patch, so updates to different fields never overwrite each other (model-0007 invariant 2). Values are stored as canonical JSON (sorted keys, no spaces). It publishes the whole new value on `state.<key>` only if the value changed.
- `tau bus get <key>` prints the current value; `tau bus subscribe state.<key>` delivers the current value at once, then each change.

Triggers (a command run per message, with a hop limit) are specified in a later layer.

## Executable BDD Specification

Executable Gherkin scenarios live in [bus.feature](bus.feature) and execute via `pytest-bdd` against a real local `nats-server`.
