---
id: adr-0003
kind: adr
status: accepted
title: Architecture, Verification, Telemetry, Channels, and Release Invariants
applies_to: repo
---

# ADR-0003: Architecture, Verification, Telemetry, Channels, and Release Invariants

> Terms updated by TEP-0003 (#209): archetype → package kind, capability matrix → support matrix.

> Terms updated by TEP-0004: `entrypoints/` → `driving/`, `adapters/` → `driven/`.

## Decision

### 1. Workspace Layout & Hexagonal Boundaries

- Runtime-first top-level workspaces (`py/`, `ex/`, `rs/`, `js/`, `sh/`), organized using each runtime's **native flat monorepo semantics** (no `packages/<project>/src/<project>/` ceremony per CLI):
  - **Python (`py/`):** One flat package `py/tau/{domain,contracts,driven,app,driving}/` + `py/tests/` + `py/pyproject.toml`. No `py/packages/` workspace split—`tau` is the monolithic platform/governance CLI and standalone tools (e.g., `chatgpt-export`) are thin entrypoints exposed in `[project.scripts]`.
  - **Elixir (`ex/`):** Native Mix (`ex/lib/tau/...`).
  - **Rust (`rs/`):** Native Cargo (`rs/src/...`, adding workspace crates only on a real compilation/isolation boundary).
  - **JS / Bun (`js/`):** Native Bun (`js/src/...`).
- **Programs are emitted artifacts, not separate project folders:** CLIs and tools live as thin files under `driving/` (e.g., `py/tau/driving/chatgpt_export.py`), exposed via `[project.scripts]` and emitted as Homebrew formulas.
- Standard internal layers: `domain/` (pure deep modules, zero IO/framework imports), `contracts/` (schemas, public types, ports/Protocols, errors), `driven/` (import-fenced outbound IO including trust-boundary parsing and `env`), `app/` (transport-agnostic, resource-oriented `<resource>.<verb>` library-first API composing `driven/` + `domain/`), `driving/` (thin, declarative inbound CLI/HTTP/TUI/MCP/control-plane dispatch, rendering, and error boundaries; forbidden from importing `driven/` directly). See `docs/standards/api-and-entrypoints.md`.

### 2. Package Kinds, Context & Channels

- **`script`:** Flat POSIX `/bin/sh` or single-file Python; lint + test.
- **`tool`:** Hexagonal layers, library-first in-process API, typed Config + Env adapter, structured JSON/JSONL output, scoped cascading **Context**.
- **`service`:** Everything in `tool` plus live full-duplex **Control Plane** (default `control socket` adapter or Elixir node/REPL), **OpenTelemetry** + JSONL logs, and **Software Channels** (`stable → beta → alpha` cascading boolean maps in CUE) supporting live channel switching, reactive subscriptions, and per-request/per-scope Context overrides.
- Every flag is strictly boolean, flat `if/else` (optimized for deletion), and carries `owner` + `review_after` (or `permanent: true`).
- **Sync-vs-Async & Config Boundary:** `domain/` and `contracts/` are always synchronous (**Sans-IO**). Config reads (`config.get(path)`) are strictly synchronous (**Pull-Sync, Push-Async**—reads never await IO; live reloads/watchers push snapshots asynchronously and `ContextVar` isolates concurrent `asyncio.Task` scopes). `script` and one-shot `tool` CLIs default to sync; `async` lives strictly at IO `driven/` and `driving/` for concurrent-IO tools and `service` apps.

### 3. Versioning, Releases & Tag Immutability

- **3-zone versioning:** SemVer (`v0.1.0` default initial release) applies to published packages/artifacts (`<pkg>/vX.Y.Z`), canonical schemas/persisted formats/wire protocols, and cross-repo contracts. Closed internal callers inside `tau` refactor directly in place.
- **Staged deprecation:** Native deprecation markers + AI-consumable migration note + `ast-grep` audit; delete once callers hit zero.
- **Immutability & provenance:** Single annotated semantic tag protected by **GitHub Tag Rulesets**, signed with SSH, and paired with **GitHub Artifact Attestations** and Homebrew SHA-256 pinning.

### 4. Verification, Telemetry & Docs-as-Data

- **Testing:** Deep-module boundary tests (behavioral, property-based, differential, snapshot) with mandatory **Red→Green** (or **Green→Red→Green** for legacy). Mutation testing scopes to `domain/` (diff-scoped on PRs, full sweeps nightly) with a ≥90% `domain/` branch-coverage floor.
- **4-tier cadence:** Agent post-edit hooks + local/pre-push → PR affected-only gate → Merge to `main` → Nightly/pre-release (including free GitHub `CodeQL` on public `tau`, `jscpd` duplication check, SemVer API diffing, and anti-defensive `ast-grep` rules).
- **Linter litmus test:** Enforce statically only when mechanically decidable, <5% false positives, real violation cost, and tier-fast.
- **Cross-runtime parity:** Tracked via a Support Matrix, shared conformance fixtures in `schemas/conformance/`, scope-tagged corrective actions for misses, and a JIT runtime activation checklist.
- **CI telemetry:** Emit public-safe `ci-telemetry.jsonl` workflow artifacts queried locally via DuckDB (`mise run ci:stats`), with a swappable sink adapter to graduate to Cloudflare R2 or `illmatic` OTel later.
- **Docs-as-Data:** Root `AGENTS.md` (`CLAUDE.md` symlink) + nested `<ws>/AGENTS.md` for automatic progressive disclosure; lean CUE-validated YAML front matter; commit only tiny sorted registries (`docs/INDEX.md`, flag/deprecation registries); generate deep AST/API views on demand.
