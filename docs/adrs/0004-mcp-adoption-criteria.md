---
id: adr-0004
kind: adr
status: accepted
title: MCP Adoption Criteria and CLI-First Agent Interfaces
applies_to: repo
depends_on:
  - adr-0003
---

# ADR-0004: MCP Adoption Criteria and CLI-First Agent Interfaces

> Terms updated by TEP-0004: `entrypoints/` → `driving/`, `adapters/` → `driven/`.

## Decision

`tau` is **CLI-first** for agent-facing interfaces and does **not** ship an MCP (Model Context Protocol) server by default.

- **CLIs (`--json`) + `mise` tasks** are the default interface for coding agents with terminal access. They are composable, testable, and shared by both humans and agents.
- **Skills and `AGENTS.md`** are the default mechanism for teaching agents *when and how* to invoke existing commands and repo workflows.
- **MCP servers** are deferred until a concrete trigger below is met, at which point they are implemented as thin `driving/` adapters over the existing `domain/` and `contracts/` layers (per `adr-0003`).

## Triggers for Adding an MCP Server

Add an MCP entrypoint only when at least one of the following holds:

1. **No-shell clients:** A `tau` capability must be called from an agent host that lacks terminal access (e.g., desktop or web chat clients).
2. **Warm / stateful sessions:** Spawning a CLI per invocation is too slow because the tool requires a persistent connection, in-memory index, language server, or loaded ML model.
3. **Strict capability boundary:** An untrusted or sandboxed agent needs access to a narrow, schema-validated set of actions without arbitrary shell execution.
4. **Remote / shared service:** A hosted `tau` service needs to expose tools or subscribable resources over HTTP with protocol-level auth (e.g., OAuth).

## Rationale

- **Subtract Before You Add / Laziness Protocol:** Maintaining an MCP server adds transport, lifecycle, and schema plumbing that duplicates capabilities already available via `mise` and CLIs.
- **Context-window cost:** Every MCP tool schema is injected into the model's prompt on every turn, whereas CLIs and `AGENTS.md` progressive disclosure only consume context when invoked.
- **Zero penalty for waiting:** Because `tau` enforces hexagonal boundaries (`domain/`, `contracts/`, `driven/`, `driving/`), wrapping an existing capability in an MCP entrypoint later requires no domain refactoring.

## Consequences

- New `tau` programs default to thin CLI `driving/` with structured output (`--json`) rather than MCP servers.
- If a future program meets one of the triggers above, its MCP server lives in `driving/` alongside (not replacing) its CLI, calling the same `domain/` and `contracts/` modules.
