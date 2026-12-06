---
id: adr-0003
kind: adr
status: accepted
title: Architecture, Verification, Telemetry, Channels, and Release Invariants
applies_to: repo
---

# ADR-0003: Architecture, Verification, Telemetry, Channels, and Release Invariants

## Decision

### 1. Workspace Layout & Hexagonal Boundaries

- Runtime-first top-level workspaces (`py/`, `ex/`, `rs/`, `js/`, `sh/`), two levels deep max: `<ws>/packages/<kebab-name>/`.
- Start as a **deep module** inside an existing package; extract a new package only on one of four forces: heavy/isolated deps, independent release/Homebrew artifact, reuse across 2+ packages, or explicit isolation boundary.
- Shared platform packages use the `tau-` prefix (`tau-core`, `tau-gov`); products/tools use plain `kebab-case` names (language-idiomatic `snake_case` inside `src/`/`lib/`).
- Standard internal layers (create only layers a package uses): `domain/` (pure logic, zero IO/framework imports), `contracts/` (schemas, ports, errors), `adapters/` (import-fenced outbound IO including `env`), `entrypoints/` (inbound CLI/HTTP/TUI/control-plane wiring and error boundaries).

### 2. Application Archetypes, Context & Channels

- **`script`:** Flat POSIX `/bin/sh` or single-file Python; lint + test.
- **`tool`:** Hexagonal layers, library-first in-process API, typed Config + Env adapter, structured JSON/JSONL output, scoped cascading **Context**.
- **`service`:** Everything in `tool` plus live full-duplex **Control Plane** (default `control socket` adapter or Elixir node/REPL), **OpenTelemetry** + JSONL logs, and **Software Channels** (`stable → beta → alpha` cascading boolean maps in CUE) supporting live channel switching, reactive subscriptions, and per-request/per-scope Context overrides.
- Every flag is strictly boolean, flat `if/else` (optimized for deletion), and carries `owner` + `review_after` (or `permanent: true`).

### 3. Versioning, Releases & Tag Immutability

- **3-zone versioning:** SemVer (`v0.1.0` default initial release) applies to published packages/artifacts (`<pkg>/vX.Y.Z`), canonical schemas/persisted formats/wire protocols, and cross-repo contracts. Closed internal callers inside `tau` refactor directly in place.
- **Staged deprecation:** Native deprecation markers + AI-consumable migration note + `ast-grep` audit; delete once callers hit zero.
- **Immutability & provenance:** Single annotated semantic tag protected by **GitHub Tag Rulesets**, signed with SSH, and paired with **GitHub Artifact Attestations** and Homebrew SHA-256 pinning.

### 4. Verification, Telemetry & Docs-as-Data

- **Testing:** Deep-module boundary tests (behavioral, property-based, differential, snapshot) with mandatory **Red→Green** (or **Green→Red→Green** for legacy). Mutation testing scopes to `domain/` (diff-scoped on PRs, full sweeps nightly) with a ≥90% `domain/` branch-coverage floor.
- **4-tier cadence:** Agent post-edit hooks + local/pre-push → PR affected-only gate → Merge to `main` → Nightly/pre-release (including free GitHub `CodeQL` on public `tau`, `jscpd` duplication check, SemVer API diffing, and anti-defensive `ast-grep` rules).
- **Linter litmus test:** Enforce statically only when mechanically decidable, <5% false positives, real violation cost, and tier-fast.
- **Cross-runtime parity:** Tracked via a Capability Matrix, shared conformance fixtures in `schemas/conformance/`, scope-tagged hill-climb misses, and a JIT runtime activation checklist.
- **CI telemetry:** Emit public-safe `ci-telemetry.jsonl` workflow artifacts queried locally via DuckDB (`mise run ci:stats`), with a swappable sink adapter to graduate to Cloudflare R2 or `illmatic` OTel later.
- **Docs-as-Data:** Root `AGENTS.md` (`CLAUDE.md` symlink) + nested `<ws>/AGENTS.md` for automatic progressive disclosure; lean CUE-validated YAML front matter; commit only tiny sorted registries (`docs/INDEX.md`, flag/deprecation registries); generate deep AST/API views on demand.
