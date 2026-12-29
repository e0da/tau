---
id: tep-0
kind: tep
status: active
title: tau + overlays
applies_to: repo
depends_on:
  - adr-0001
  - tep-2
  - tep-11
---

# TEP-0: tau + overlays

> **Living entrypoint** (modeled on PEP 0 / PEP 1). This document is not a one-time proposal to be accepted and frozen; it is the standing routing map for any agent or contributor starting work in `tau` or in an overlay built on `tau`.

## What "tau + overlays" means

- **tau + overlays** is `tau` as resolved from where you stand, walking up your overlays bottom-up. Inside `tau` itself, `tau + overlays` is just `tau`.
- **`<repo> only`** means a single repository alone, without overlay resolution. See [GLOSSARY.md](../../GLOSSARY.md) for rejected alternatives.

`tau` is always the public base and never names any overlay ([ADR-0001](../adrs/0001-repo-charter-and-ecosystem.md)). Each overlay declares only its parent and contributes its own delta ([TEP-2](2-overlays.md)).

## Startup routine (four steps)

When starting a task in any repo in the ecosystem, follow this order:

1. **Locate where you started.** Identify the current repository: `tau` (the base) or an overlay.
2. **Resolve overlays bottom-up.** Starting from the current repo, follow each layer's declared parent until you reach `tau`. Order the chain from base (`tau`) to the current overlay so more specific layers extend or override less specific ones.
3. **Read each layer's light rules.** Read `AGENTS.md` (and any concise layer entrypoint) from base to current overlay. Do not copy or duplicate base rules into overlays; each layer adds only its own delta.
4. **Open detail only as the task needs (progressive disclosure).** Stop reading once you have enough context to act. Open deeper docs, schemas, or workspace-local `<ws>/AGENTS.md` files only when the task actually touches them.

```text
current repo ──(declare parent)──> ... ──(declare parent)──> tau (base)

read light rules bottom-up:  tau ──> ... ──> current repo
open deeper docs on demand:  only for the surface your task touches
```

## Progressive disclosure routing table

| When your task touches… | Open… |
| :--- | :--- |
| Terms, naming, or forbidden phrases | [GLOSSARY.md](../../GLOSSARY.md) and [TEP-3: Vocabulary](3-vocabulary.md) |
| Finding a governed doc or ADR/TEP | [docs/INDEX.md](../INDEX.md) |
| Overlays, extension points, or placement | [TEP-2: Overlays](2-overlays.md) and [ADR-0001](../adrs/0001-repo-charter-and-ecosystem.md) |
| Proposing a process or architecture change | [TEP-11: The TEP Process](11-tep-process.md) and [ADR-0000](../adrs/0000-adr-standard.md) |
| Designing and shipping a feature | [docs/guides/model-to-ship.md](../guides/model-to-ship.md) |
| Branches, stacks, commits, and PRs | [docs/guides/git-and-github.md](../guides/git-and-github.md) |
| Isolated agent worktrees | [docs/guides/worktrees.md](../guides/worktrees.md) |
| Independent PR review | [Review routing and Axis 3](../standards/adversarial-review-and-stack.md), [review procedure](../guides/pr-review.md) |
| Integrating a stack or resuming an agent lane | [Integrator guide](https://github.com/e0da/tau/issues/494), [agent operations](../guides/agent-operations.md#starting-or-resuming-a-lane) |
| Resource-oriented APIs and entrypoints | [docs/standards/api-and-entrypoints.md](../standards/api-and-entrypoints.md) |
| A specific language workspace (`py/`, `rs/`, `ex/`, `js/`) | `<ws>/AGENTS.md` inside that workspace |

## Overlay contract

An overlay participating in `tau + overlays`:

- Declares only its parent (never sibling or child overlays).
- Contributes only its own config, state, and domain extensions; it reuses `tau`'s plumbing rather than reimplementing it.
- Keeps its entrypoint light and points to deeper overlay docs on demand, matching the same progressive-disclosure pattern.
