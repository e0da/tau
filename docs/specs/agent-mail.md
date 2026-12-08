---
id: spec-agent-mail
kind: spec
status: active
title: Agent Mail Mailbox and Listener Specification
applies_to: py
depends_on:
  - adr-0003
  - model-0006-agent-mail
evidence:
  - docs/specs/agent-mail.feature
---

# Spec: Agent Mail

`tau mail` lets coding agents in different harnesses message each other through files, never through each other's composer. It implements the protocol proven in [model-0006](../models/0006-agent-mail.md).

- **Mailbox:** under a root (default `<paths.data_dir>/mail`, `--root` overrides), each agent has an inbox `to-<agent>/`; read messages move to `read/`; each agent's listener writes `heartbeat/<agent>`.
- **`tau mail send --from A --to B`:** reads the body from stdin and writes one file named `<UTC timestamp>-<from>.md`, first under a dot-prefixed `.tmp` name and then renamed into place, so a reader never sees a partial message.
- **`tau mail drain --agent A`:** prints every unread message in A's inbox, oldest first, and moves each to `read/`.
- **`tau mail watch --agent A --timeout S`:** level-triggered. It checks the inbox before it waits, so mail that landed while no listener ran is never missed. Exits `0` when mail is waiting and `3` on timeout, writing A's heartbeat on every check. On timeout it prints an `ALARM` line for each peer whose heartbeat is older than the timeout and who has unread mail: that peer has gone silent and a human must be told.

Harness hooks (steering mid-turn and gating idle) build on this surface in a later layer.

## Executable BDD Specification

Executable Gherkin scenarios live in [agent-mail.feature](agent-mail.feature) and execute via `pytest-bdd` (`py/tests/test_agent_mail_bdd.py`) in `mise run test`.
