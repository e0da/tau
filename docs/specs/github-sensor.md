---
id: spec-github-sensor
kind: spec
status: draft
title: GitHub Sensor and Claude Harness Hook Specification
applies_to: py
depends_on:
  - model-0009-github-sensor
  - model-0007-bus
evidence:
  - docs/specs/github-sensor.feature
---

# Spec: GitHub Sensor and Claude Harness Hook

Stage 3 of the Claude-side part of #464. This spec is derived from [model-0009](../models/0009-github-sensor.md). There is no implementation yet. The scenarios run against the model and the closed schema, and the implementation will be bound to the same scenarios when it lands.

- **Sensor:** level-triggered. A `gh event listen` event only wakes it. A reconcile (a batched GraphQL read of current state) runs after every reattach and on a fixed interval, and it is the only source for issues. Each change is published as one bus message whose `data` is a `#SensorChange` (`schemas/github-sensor.cue`). The message's CloudEvent envelope carries its id, time and trace.
- **Dedupe key:** `(repo, kind, number, version)`, never the message id.
- **Order:** `updated_at`, from GitHub. A head SHA names a version but has no order.
- **Visibility:** required, either `private` or `public`. A change with an unknown visibility fails validation and is refused, never routed to a public topic.
- **Claude harness hook:** `PostToolUse` injects the member's undrained messages as an **inbox summary** (provisional term, pending the vocabulary owner). `Stop` refuses to go idle while any remain. A failed bus read allows the turn and is logged. It reuses `tau.adapters.mail_claude.ClaudeCodec`.

## Open, outside this spec

- The resource noun and event word for the CloudEvent type, which go in `schemas/vocabulary.cue` and belong to the vocabulary owner.
- The reconcile interval, the GraphQL budget, and which host runs the sensor (a TEP-0008 role).

## Executable BDD Specification

[github-sensor.feature](github-sensor.feature) runs through `pytest-bdd` (`py/tests/test_github_sensor_bdd.py`) in `mise run test`.
