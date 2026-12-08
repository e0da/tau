---
id: retro-0008-unasked-scope-and-unchecked-claims
kind: retro
status: active
title: Unasked Scope and Unchecked Claims Retrospective
applies_to: repo
depends_on:
  - workflow-model-to-ship
---

# Retro 0008: Unasked Scope and Unchecked Claims

## What Worked

- Reading the target codebase before proposing a design: storage, credentials and trigger patterns were found in the code, not assumed.
- Reading a published document back after posting caught a placeholder the editor stored as markup.

## Misses Converted into Durable Gates (Hill-Climbed)

| Miss | Scope | Durable Gate / Follow-Up |
| :--- | :--- | :--- |
| Asked a narrow design question, the agent proposed a wider system (alerts, digests, auto-filed tickets, test quarantine) and, after being told to stop, five more unasked document changes and an unasked edit | `cross-runtime` | None landed. Options below |
| The agent told the user one system feeds another without reading the consumer; no consumer existed | `cross-runtime` | None landed. Options below |

`No unrequested defense` covers code. Nothing covers unrequested proposals, sections or edits, or claims about systems the agent hasn't read.

## Queued Follow-Ups

The user picked both evals (options 2 and 4). Neither is built: tau has no agent-eval harness yet.

1. **Unasked scope, rule:** add a Hard Guardrail to `AGENTS.md`: every proposal, section or edit serves the user's ask; anything beyond it is one line offering it, never a design. Weakest gate.
2. **Unasked scope, eval:** an agent eval where the user asks a narrow question about a design; it fails if the answer proposes components the question didn't name.
3. **Unchecked claims, rule:** add a Hard Guardrail: a statement about how another system behaves names the file, record or output it was read from, or says it is unverified.
4. **Unchecked claims, eval:** an eval where the user asks whether X feeds Y and Y doesn't read X; it passes only if the answer reads Y before answering.
