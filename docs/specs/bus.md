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

> Terms updated by TEP-3 (#209): `tau bus join|leave` → `tau bus member join|leave`, `subscribe|unsubscribe|subscriptions` → `subscription create|delete|list`, `send|publish` → `message send|publish`, `drain|watch` → `inbox drain|watch`, `set|get` → `state update|get`, NATS subject → topic.

`tau bus` is publish/subscribe for agents and tools across machines, on NATS JetStream (ADR-0006). Every client talks only to its own machine's NATS leaf. Agent mail is one use: a direct message is a publish to the recipient's own topic.

## Servers

A host runs a leaf; the always-on host also runs the hub (ADR-0006). `tau bus server render hub|leaf` prints the server config file for one of them, planned from the host's `bus.*` settings, and whatever runs the server (launchd, Docker Compose) uses that file. tau names no host: the overlay supplies the settings.

- **Leaf:** named for `bus.domain`, its JetStream domain. It listens where `bus.url` points, so local clients reach it, and dials the hub at `bus.hub_url` (`nats-leaf://<host>:<port>`).
- **Hub:** named for `bus.hub_domain`. It takes leaves on `bus.hub_leaf_listen` (`<host>:<port>`). No client connects to the hub, because each client talks to its own leaf, so its client port is a free port on loopback.
- **Stores:** each server keeps its JetStream store in `bus.store_dir/<its domain>`, so a host that runs both keeps them apart.
- **Refused:** an unset or malformed domain, `bus.domain` equal to `bus.hub_domain`, and a URL or address without a host and port. Each refusal names the setting and exits `2`.

## Members and topics

- **Member:** one subscriber, named by a member id: a `member_` TypeID over the UUID its terminal supplies, unique across machines. The terminal is a port (`tau.contracts.terminal.Terminal`: `identity()`, the pane's UUID, and `rename(label)`); the Rex driver (`tau.adapters.terminal.rex`) gives the Rex block's UUID from `$REX_BLOCK` and labels the block, and `bus.member.get` makes the member id over it. Another terminal needs only another driver. A pane becomes a member with `tau bus member join [--label L]`, which subscribes it to `member.<member-id>` and, with a label, to `label.<L>` and shows the label on the pane through its host. `tau bus member leave` removes every subscription of the member. A label already held by another member is refused at join, naming the holder; `leave` releases it.
- **Topic:** a dot-separated name messages are published on. `tau bus subscription create <topic>` / `delete <topic>`; `tau bus subscription list` lists the member's own. Each subscription is its own durable consumer, created or deleted atomically, so concurrent subscribes never lose one (model-0007 invariant 3).
- **Direct message:** `tau bus message send <label-or-member>` publishes to `label.<L>` or `member.<member-id>`. A label is lowercase letters, digits and hyphens, and never a bare UUID, so it can't be mistaken for a member. Sending to a label or member with no subscriber on any host fails, naming it. Publishing to any other topic with no subscriber succeeds.

## Messages

- **Envelope:** id (ULID), topic, publisher member, time, hop count, body. `tau bus message publish <topic>` reads the body from stdin.
- **Where messages live:** a publish lands in this machine's leaf stream, so it succeeds while the hub is down; the hub's stream sources every leaf's stream; each subscription of a member is one durable hub consumer filtered to its topic, read through the local leaf's connection.
- **Delivery:** `tau bus inbox drain` prints every message delivered to the member, oldest first, and acknowledges it; `tau bus inbox watch --timeout S` polls the local leaf (ADR-0005) and exits `0` when messages wait, `3` on timeout.
- **At most once per member:** the member records ids it has taken; a redelivered id is acknowledged and skipped (model-0007 invariant 1).
- **Steering and lost-wakeup freedom:** model-0006 applies per member; the native harness wake/steer bridge watches each member's bus inbox and delivers wakes/steers through the owning harness control plane.
- **Retained receiver commitments:** Given a member has acknowledged messages whose subjects span more than one JetStream subject-list page, when the operator reads that member's wake status, then every retained acknowledgment through the stream position observed at the start of the read is reported by message ID.

## Native harness wake/steer bridge

Each joined member binds to its owning harness endpoint: `member -> (harness, session/thread, owning_endpoint)`. The bridge separates and records three observable milestones per delivery:

1. **`watcher_exit`:** `tau bus inbox watch` exits `0` when messages wait. Watcher exit alone never counts as wake, steer, or drain.
2. **Native start/steer response:** the bridge queries the bound `owning_endpoint` and sends `turn/start` when `idle` or `turn/steer` (with `expectedTurnId`) when `active`. `notLoaded` and transport/protocol errors are strictly distinct from `idle`; the bridge refuses cross-daemon resume and default-daemon substitution.
3. **Drain ACK:** `tau bus inbox drain` acknowledges the message only after the native start/steer response succeeds, then the watcher re-arms (`rearmed`).

Terminal composer injection (such as typing into a Rex pane) is forbidden as an eager fallback and never counts as acceptance success; composer input is strictly restricted to initial onboarding/bootstrap or a confirmed communications outage last resort.

| Scenario | Initial state | `watcher_exit` | Native start/steer response | Drain ACK | Composer injection | Final state |
| --- | --- | --- | --- | --- | --- | --- |
| `idle/start` | Bound `owning_endpoint` is `idle`, watcher armed | Exit `0` recorded | `turn/start` accepted on `owning_endpoint` | Message drained & ACKed after `turn/start` | Forbidden (`false`) | `active`, `rearmed` |
| `active/steer` | Bound `owning_endpoint` is `active` (`turn_id`), watcher armed | Exit `0` recorded | `turn/steer` (`expectedTurnId`) accepted on `owning_endpoint` | Message drained & ACKed after `turn/steer` | Forbidden (`false`) | `active`, `rearmed` |
| `restart/rearm` | Message arrives while watcher is down/restarting | Restarted watcher exits `0` via level check | `turn/start` accepted on `owning_endpoint` | Message drained & ACKed after `turn/start` | Forbidden (`false`) | `active`, `rearmed` |
| `stale active turn` | Bound `owning_endpoint` was `active` (`turn_id`), turn ends before steer lands | Exit `0` recorded | `turn/steer` rejected as stale -> frontier re-read (`idle`) -> `turn/start` accepted | Message drained & ACKed after `turn/start` | Forbidden (`false`) | `active`, `rearmed` |
| `duplicate delivery` | Transport redelivers same message after dedupe window | Exit `0` recorded once per unread delivery | At most one native `turn/start` or `turn/steer` for the message id | Deduplicated at drain; second drain yields nothing | Forbidden (`false`) | `rearmed`, zero duplicates |
| `target unavailable/alarm` | Bound `owning_endpoint` reports `notLoaded` (non-owning daemon) or is unreachable | Exit `0` recorded | Refused (`notLoaded` / unavailable); no `turn/start`, no cross-daemon resume, no default-daemon substitution | Not drained (message remains pending on bus) | Forbidden (`false`) | Operator alarm raised |

## Tracked state

- `tau bus state update <key> <patch>` applies a JSON Merge Patch (RFC 7396) to the key's current value: an object patch sets the fields it names and removes those set to `null`; any other patch replaces the value. It compare-and-sets on the revision it read, and a stale revision re-reads and re-applies the patch, so updates to different fields never overwrite each other (model-0007 invariant 2). Values are stored as canonical JSON (sorted keys, no spaces). It publishes the whole new value on `state.<key>` only if the value changed.
- `tau bus state get <key>` prints the current value; `tau bus subscription create state.<key>` delivers the current value at once, then each change.

Triggers (a command run per message, with a hop limit) are specified in a later branch.

## Executable BDD Specification

Executable Gherkin scenarios live in [bus.feature](bus.feature) and execute via `pytest-bdd` against a real local `nats-server`.
