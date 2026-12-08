---
id: adr-0005
kind: adr
status: accepted
title: Agent Mail Listeners Poll the Mailbox Instead of Waiting on File Events
applies_to: repo
depends_on:
  - adr-0003
  - model-0006-agent-mail
  - spec-agent-mail
---

# ADR-0005: Agent Mail Listeners Poll

## Decision

`tau mail watch` polls the inbox folder on a fixed interval (default 2 s). It does not wait on file-system change notifications (FSEvents, kqueue, inotify). The folder's contents are the only source of truth.

## Rationale

- **Level, not edge.** A poll reads what is actually in the folder. A change notification is a one-shot signal: queues overflow, network file systems and remote disks over ssh deliver none, and a listener that is down when one fires never sees it. model-0006's one-shot-ping seeded bug is exactly this failure: mail that lands while the listener re-arms is never read.
- **The timer is needed anyway.** The listener must wake on a schedule to write its heartbeat and check for a silent peer, so an event-driven listener would still poll.
- **The cost is negligible.** At most one interval of delay against agent turns of seconds to minutes, and one directory listing per interval.

## Revisit when

Delivery delay is measured to matter. Then add notifications only as an accelerator: an event wakes the listener early, the listener still re-reads the folder, and the poll stays as the backstop, so a lost event costs one interval, never a message.
