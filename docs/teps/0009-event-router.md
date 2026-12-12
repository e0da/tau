---
id: tep-0009
kind: tep
status: draft
title: Reactive Event Router and Job Runners
applies_to: repo
depends_on:
  - tep-0000
  - tep-0001
  - tep-0003
  - tep-0004
occurrences:
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/issues/308
    note: "Agent slips (an unread review report for an hour, work held for a merge, a branch idle with open PRs) were caught only by a person reading terminal panes. The signals already existed in hooks, GitHub and the review mailbox, but nothing joined them."
glossary:
  - term: Event
    definition: "A fact that happened, carried as a bus Message with a CloudEvents 1.0 envelope, a TEP-0003 C4 topic (`tau.[<ns>.]<resource>.<happened>`), a source, causation and correlation IDs, and data checked by its versioned wire contract."
  - term: Sensor
    definition: "An inbound entrypoint (or poller calling a driven adapter) that turns a raw signal (a harness hook, a GitHub webhook or poll, a mailbox file, a git hook) into events on the bus. It holds no rules."
  - term: Binding
    definition: "Declarative config that maps a pattern over events and state, in a mode, to an action. tau ships defaults; an overlay contributes its own as policies (TEP-0002)."
  - term: Gesture
    definition: "A temporal pattern a binding matches: hold (a state lasting past a duration), repeat (N events in a window), chord (several events joined within a window) and mode (the context that selects the active bindings)."
  - term: Job
    definition: "A typed request for work, sent as an event on a work queue, run once by a runner and acknowledged. Its contract is language-neutral, so which runtime runs it is a routing choice."
---

# TEP-0009: Reactive Event Router and Job Runners

## Summary

tau gets one event fabric and a reactive router on it. Sensors publish raw signals as typed events; a pure state model folds them; bindings match gestures over that state and fire actions; actions emit events, so rules compose into DAGs. Jobs are events on a work queue, run by supervised runners. The router and runners are tau's first Elixir/OTP service (ADR-0002), NATS JetStream stays the fabric, and wire contracts have one source, in CUE.

## Motivation

The signals that show an agent has slipped already exist: hook calls, pushes, PR events, review reports. Each is read by hand, late. A watcher written as one script would hard-code its thresholds and actions, and the next watcher would copy it. The input stack of a game engine is the better shape: a sensor reads raw device state, a model maps it to declarative input state, bindings map that state to actions by context. Mapped onto TEP-0004, every part has an existing home.

## Requirements

- **REQ-1.** Every event and job has one wire contract, written in CUE, versioned in its contract schema, and listed in one registry. Python and Elixir use code generated from it; nothing redefines it.
- **REQ-2.** Sensors hold no rules, and rules touch no IO. A rule can be tested by replaying recorded events with no bus, harness or network.
- **REQ-3.** Bindings are config. A threshold, window or action changes without a code change, and an overlay contributes bindings under TEP-0002's rules.
- **REQ-4.** An action never acts outside its declared scope. The first action, reflect, only sends one prompt and records the answer.
- **REQ-5.** Every event carries causation and correlation IDs, so any action traces back to the events that caused it.
- **REQ-6.** Handlers are idempotent and stateless; state lives in one store. A redelivered event changes nothing twice.
- **REQ-7.** The rule graph is acyclic. Registering a binding that closes a cycle is refused, naming the cycle.

## The five parts

| Part | TEP-0004 layer | What it is |
| --- | --- | --- |
| Sensor | entrypoints (pollers call driven adapters) | Harness hooks, GitHub webhooks/pollers, the review mailbox, git hooks. Each publishes raw signals as events. |
| State model | domain | Pure folds from events to per-resource state (an agent's mode, its open PRs, its last report read). |
| Binding | config (TEP-0002) | Pattern + mode → action, with thresholds and windows. |
| Gesture | domain | The temporal patterns bindings use. |
| Action | app | Use cases: reflect, hand off, brief a reviewer, flag the coordinator. Each emits events. |

## Routing

Actions emit events, so a binding can react to an action's result, and rules compose into DAGs without a scheduler. Choreography (each rule reacts to events) is the default; a process manager (one stateful coordinator) is used only for a long flow with compensation. The registry builds the rule graph and refuses cycles (REQ-7). The event log is replayable: tests and retros rerun a recorded day against new bindings.

## Gestures

These are complex event processing patterns (in Rx terms: debounce, throttle, buffer, window).

| Gesture | Meaning | First use |
| --- | --- | --- |
| hold | a state lasts past a duration | idle with open PRs for over 2 h |
| repeat | N events within a window | 2 misses in a day |
| chord | several events joined within a window | CI red and changes requested on one PR |
| mode | context selects the active binding set | building, reviewing, waiting for a person |

Debounce (collapse a burst, such as a restack's pushes) and tap-versus-hold come later, each only when a real slip needs it.

## Wire contracts

The contracts spike (#308) settled the pipeline: CUE → JSON Schema → generated Pydantic models and Elixir validation, with an AsyncAPI 3.1 document describing the topics (AsyncAPI's channel objects). CUE, JSON Schema, Pydantic and Elixir gave the same verdict on every fixture. Three rules follow from what broke:

1. A shared envelope is a hidden CUE field, inlined into each closed event. A closed definition embedded in another exports as `$ref` plus `additionalProperties: false`, which rejects every valid event.
2. Wire fields are marked required (`id!:`). A CUE field with a concrete value is otherwise optional in the export.
3. Wire contracts carry no defaults; CUE defaults don't survive the export. The producer sends every field; defaults belong in bindings.

A conformance suite runs every fixture through every checker and requires one verdict. Port interfaces stay hand-written per language (`typing.Protocol`, Elixir behaviours) and carry the generated types. The bus `Envelope` in `py/tau/contracts/bus.py` and the normalized hook input in `py/tau/contracts/mail.py` are wire formats and move to CUE.

## Runtime

ADR-0002 puts servers and concurrent systems on Elixir/OTP and keeps tools and CLIs in Python. The router is a server.

- **Leverage:** OTP supervision; Registry and ETS for live state; Broadway reading NATS JetStream; :telemetry and OpenTelemetry.
- **Build:** the contracts, the gestures, the bindings config and the rules.
- **Fabric:** NATS JetStream stays, because hooks, CLIs and hosts publish from outside the BEAM.
- **Jobs:** typed events on a JetStream work queue. Runners default to Elixir, sharing dispatch and execution code with the router (pattern matching fits routing). Python keeps hooks, CLIs and sensors, and runs a job only through an explicit adapter (a Python-only library), asyncio-native when it does. Oban only if the BEAM side needs its own durable jobs.
- **Queues:** per job type, as bindings: retention, ack wait, max deliver, backoff, max in flight, priority, dead-letter topic.
- **Moving a workload:** the job contract is language-neutral, so moving one is a routing change: weighted or affinity routing per job type, a shadow run that compares outputs, cutover, rollback by config. OTP hot code loading covers in-place upgrades.

Scaling is not built ahead of need. It comes from the properties above, each wanted for its own sake: shared-nothing handlers, explicit state in one store, idempotency, backpressure, versioned contracts and supervision.

## Placement

tau holds the fabric, contracts and registry, gestures, router, runners, queue design, and the agent mechanism (definition format, launcher, rules engine). An overlay holds its agents, their thresholds and bindings, and its hosts. Adding a runtime triggers the runtime placement review in #262: every Python component gets a verdict (move, stay or split) and a migration order.

## Considered

- **Apache Airflow:** batch data DAGs on Python with a heavy scheduler. Event choreography plus a work queue covers these DAGs without one.
- **A Python service:** possible, but ADR-0002 already chose OTP for servers, and supervision, pattern matching and hot upgrades are the parts this needs.
- **Oban Pro Workflows:** paid; revisit only if a real long flow needs it.
- **Hand-written schemas per language:** the drift REQ-1 exists to prevent.

## Rollout

1. Land `schemas/events.cue`, its export, the generated models and the conformance suite. Move the bus envelope onto it.
2. Bus reliability fixes #100, #101 and #130 land first; the router relies on them.
3. First slice: three sensors (hooks, GitHub, mailbox); hold, repeat, chord and mode; one action (reflect); replay tests built from recorded slips.
4. Thresholds and reflection prompts run first over events the hooks already see; the bus transport follows.
5. Retro after two weeks: did the router catch slips earlier than a person reading panes?

## Minimalism test

Cut any part and a requirement fails: without sensors, no signals; without the state model, rules touch IO (REQ-2); without bindings, thresholds are code (REQ-3); without the registry, contracts drift (REQ-1). Debounce, process managers, Oban and scaling work stay out until a measured need asks for them.
