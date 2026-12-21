---
id: model-0024-github-event-loop
kind: model
status: active
title: Formal Model of the GitHub Event Loop
applies_to: repo
depends_on:
  - guide-model-to-ship
  - model-0023-principal-authority
evidence:
  - models/github_event_loop/github_event_loop.qnt
  - py/tests/test_github_event_loop_model.py
---

# Formal Model of the GitHub Event Loop

Given a signed delivery for a repository in the authority policy, when the
delivery is accepted, then the Journal captures it and queues a dispatch.
Given the same delivery ID, when GitHub retries it, then no new dispatch is queued.

Given a private repository, when the relay dispatches its event, then the
subscription is scoped to the repository's private visibility and trust boundary.

Given an armed base PR, when it merges, then the pointer clears. Given the
successor retargets to main, when the coordinator evaluates readiness, then the
successor is the only candidate to arm. The webhook emits a wake directive for this
evaluation.

The model treats capture and logical dispatch as one transition. The runtime
outbox provides at-least-once publication across relay failures. Consumers can
identify a replay by delivery ID.

The Journal service takes the signing secret from `GITHUB_WEBHOOK_SECRET` and
the authority policy from the `:tau, :journal_authority_policy` application
setting. Coordinators call `Tau.Composition.Journal.subscribe_github/5` for each
event type using an authenticated principal. Private subscriptions require a
repository read grant and matching trust boundary. PubSub operates inside the
trusted service. External clients use the visibility-scoped Journal API.

Check suites identify the subject through their associated pull request. A suite
without exactly one associated PR receives HTTP 422.

Holistic Target Design places the event in the existing Journal and outbox.
Prove It Works pairs each invariant with an executable seeded defect.
