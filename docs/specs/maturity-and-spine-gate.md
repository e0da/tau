---
id: spec-maturity-and-spine-gate
kind: spec
status: active
title: Walking Skeleton, Component Maturity, and Spine Enforcement Gate Specification
applies_to: repo
depends_on:
  - model-0011-maturity-and-spine-gate
evidence:
  - docs/specs/maturity-and-spine-gate.feature
---

# Spec: Walking Skeleton, Component Maturity, and Spine Enforcement Gate

Unified specification for `e0da/tau#551` (Walking Skeleton with Maturity Metadata: Parts 1–4) and `e0da/tau#550` (PR & Outbound Enforcement Gate, Part 4). Every invariant in this specification is backed by the formal Quint model [model-0011-maturity-and-spine-gate](../models/0011-maturity-and-spine-gate.md).

## Precedent

Every behavior in this specification extends an existing `tau` mechanism rather than introducing a parallel subsystem:

| Behavior | Existing `tau` Mechanism / Code Path | Extension / Reuse |
| --- | --- | --- |
| Part 1: Completeness check (modeled components ↔ nodes) | `py/tau/domain/architecture.py`, `py/tau/app/architecture/`, `py/tau/domain/docs.py`, `py/tau/app/docs/` | Extend the architecture & docs graph checks (run via `mise run docs:check` and `mise run check`) to verify every modeled component in a system manifest has a corresponding node path in the repository. |
| Part 2: Maturity manifest CUE schema & validation | `schemas/architecture.cue`, `schemas/doc-frontmatter.cue`, `schemas/channels.cue`, `py/tau/adapters/docs_fs.py` | Add `schemas/maturity.cue` following the existing `schemas/*.cue` contract pattern; validate manifests through the existing CUE/docs adapter layer. |
| Part 3: `tau maturity check` and `tau maturity report` CLI | `py/tau/entrypoints/cli.py`, `py/tau/app/` (`<resource>.<verb>` actions) | Register declarative `maturity check` and `maturity report` subcommands in `py/tau/entrypoints/cli.py` dispatching to `py/tau/app/maturity/` (`maturity.check`, `maturity.report`) and pure scoring in `py/tau/domain/maturity.py`. |
| Part 3: Dashboard maturity card (`#543` first card kind) | No existing maturity card in `ex/` (verified by repository search; `#543` dashboard is in flight on a sibling branch) | Emit a stable JSON card payload from `tau maturity report --format json` so the dashboard consumes it as its first card kind without duplicating scoring logic. |
| Part 4: Gate (a) max 1 open draft PR unit per agent | `py/tau/domain/pr_gate.py`, `py/tau/app/pr/wip.py`, `docs/specs/pr-wip-cap.feature` | Extend `pr_gate.py` and `app/pr/wip.py` with per-agent open-draft-unit counting (`gh stack` = 1 unit) and deadlock-free oldest/downstack ready draining on pileup. |
| Part 4: Gate (b) spine linkage, `## Precedent`, completeness, Level-1 exemption | `py/tau/domain/pr_gate.py`, `py/tau/domain/pr_hook.py`, `py/tau/adapters/gh_pr.py`, `docs/specs/pr-ready-gate.feature`, `docs/specs/pr-body-gate.feature` | Extend the existing PR ready/body gate to require linked model + linked spec containing a `## Precedent` section + passing completeness check for runtime-code PRs, and refuse Level-1 exemption for stateful subsystems. |
| Part 4: Gate (c) anti-hedging deferral scan | `py/tau/domain/pr_gate.py`, `py/tau/domain/pr_hook.py` | Add pure prose-only regex scanning (stripping fenced/inline code spans and honoring attributed maintainer quotes) to the existing PR create/ready gate. |
| Part 4: Gate (d) public-repo outbound deny-list filter | `py/tau/domain/overlay.py`, `py/tau/adapters/overlay_fs.py`, `py/tau/domain/git_hook.py`, `py/tau/adapters/git_hook.py`, `lefthook-tau.yml` | Load overlay-supplied deny-list patterns through `overlay_fs.py` (base `tau` never names any overlay) and enforce fail-closed across `issue`, `pr`, `comment` (via harness hook) and `commit`, `push` (via `lefthook-tau.yml` / `git_hook.py`). |
| Part 4: Hook bridge (`PreToolUse` fail-closed, `SessionStart` fail-open) | `py/tau/domain/hook.py`, `py/tau/app/harness_hook/`, `py/tau/adapters/harness/{claude.py,codex.py,antigravity.py}` | Wire Gate (a)–(d) into `PreToolUse` (fail-closed) and `tau maturity report` into `SessionStart` (fail-open) through the existing harness hook bridge (`#538`). |

## Architecture

| Layer | Module(s) | Responsibility |
| --- | --- | --- |
| Schema | `schemas/maturity.cue` | CUE schema for component maturity manifests (identity, `node_path`, and evidence fields only; rejects hand-entered `level` or `confidence`). |
| Domain | `tau.domain.maturity` | Pure completeness check, exact `computed_level`, monotonic `computed_confidence`, and report sorting (lowest confidence first). Zero I/O. |
| Domain | `tau.domain.pr_gate`, `tau.domain.hook` | Pure evaluation of Gates (a), (b) (including `spec_complete` / `## Precedent`), (c) (code-span stripping, maintainer-quote exemption, refined anti-hedging regex), and (d) (public outbound deny-list). |
| App | `tau.app.maturity`, `tau.app.harness_hook`, `tau.app.pr` | Transport-agnostic `maturity.check`, `maturity.report`, `PreToolUse` gate dispatch, and `SessionStart` fail-open maturity summary. |
| Adapters | `tau.adapters.docs_fs`, `tau.adapters.overlay_fs`, `tau.adapters.gh_pr`, `tau.adapters.git_hook`, `tau.adapters.harness` | File/CUE loading, overlay deny-list discovery, GitHub PR/issue inspection, git hook execution, and harness hook I/O. |
| Entrypoints | `tau.entrypoints.cli` | Declarative `tau maturity check` and `tau maturity report` commands, rendering, and exit codes. |

## Part 1 — Completeness

1. Every modeled system enumerates its canonical component set in its model and maturity manifest.
2. From the first stack, every modeled component MUST have a corresponding end-to-end node at `node_path` (a stub is allowed).
3. `tau maturity check` fails when any modeled component is missing from the manifest or its `node_path` does not exist.
4. Stacks split the complete design into reviewable PRs; they never shrink the modeled component set.

## Part 2 — Maturity Manifest (CUE)

Each manifest entry records only identity, `node_path`, and verifiable evidence:
- `id`, `system`, `node_path`
- `has_model` (bool), `has_spec` (bool), `has_tests` (bool), `has_traces` (bool)
- `mutation_score` (int, `0..100`), `ci_green_runs` (int, `>= 0`), `evidence_fresh` (bool)

`level` and `confidence` are **strictly computed**, never hand-entered:
- **Level ladder (`stub → modeled → tested → proven`):**
  - `modeled`: `has_model ∧ has_spec`
  - `tested`: `modeled ∧ has_tests`
  - `proven`: `tested ∧ has_traces ∧ mutation_score ≥ 80 ∧ ci_green_runs ≥ 1`
  - `stub`: otherwise
- **Confidence (`0..100`, monotonic in evidence and recency):**
  - Model + spec: `25`
  - Tests: `25`
  - Model traces: `15`
  - Mutation score: `15` if `≥ 80`, `8` if `≥ 50`, else `0`
  - Green CI runs: `10` if `≥ 2`, `5` if `≥ 1`, else `0`
  - Evidence fresh: `10` if `true`, else `0`

Any manifest attempting to hand-enter `level` or `confidence` fails CUE validation.

## Part 3 — Maturity Report & CLI

- `tau maturity check [--system <name>]`: validates CUE schema, verifies completeness (`node_path` exists for every modeled component), and exits non-zero on any violation.
- `tau maturity report [--system <name>] [--format table|json]`: computes exact `level` and `confidence` for every component and renders them sorted by **lowest confidence first** (tie-broken by `id`) so effort is directed by evidence.
- JSON output provides the stable schema consumed by the dashboard maturity card (`#543`).

## Part 4 — Enforcement Gate & Hook Bridge (`#550` + `#538`)

### Gate (a) — Max 1 Open Draft PR Unit per Agent (Deadlock-Free)
- A `gh stack` counts as **1 PR unit** (`unit_id`).
- On PR create: allowed only if the agent has `0` open draft units or is adding to its existing open draft unit.
- On PR ready: allowed if the agent has `≤ 1` open draft unit, OR (when draining an existing pileup of `> 1` draft units) if the PR belongs to the agent's oldest/downstack draft unit.

### Gate (b) — Runtime-Code Spine, `## Precedent`, Completeness, and Level-1 Exemption
- Non-runtime PRs (docs, specs, models, chores) pass Gate (b).
- Runtime-code PRs MUST link a formal model, link a spec that contains a `## Precedent` section (`spec_complete = has_linked_spec ∧ spec_has_precedent`), and pass the completeness check.
- **Level-1 exemption:** permitted only for **non-stateful** changes with a written stateless rationale and property test. Stateful subsystems (state machines, gates, reconciliation loops, persistence, hooks) are **never** eligible for Level-1 exemption.

### Gate (c) — Anti-Hedging Deferral Scan
- Scans PR prose **outside** fenced code blocks (`` ```...``` ``) and inline code spans (`` `...` ``).
- Refuses unquoted scope-deferring wording unless accompanied by an attributed maintainer quote (e.g., blockquote attributed to the maintainer).
- **Refined pattern (validated by 30-day precision dry run over 513 `e0da/tau` items):**
  - Matches explicit deferral/hedging phrases: `follow-up PR/issue/stack/ticket/work`, `for now`, `defer(red/ring) to (a) later/future/follow-up/phase [2-9]`, `out of scope for this PR/change/stack`, `out of scope, unresolved`, `future work`, `stubbed for later`, `leave for/until later`, `tackle later`, `address(ed) in a later/future/follow-up`.
  - Explicitly avoids bare `Phase N` (which false-positives on roadmap milestone labels like "Phase 3 review notes") and bare `out of scope` in security threat-model sections.

### Gate (d) — Public-Repo Outbound Deny-List Filter
- Fail-closed across all public-repo outbound kinds: `issue`, `pr`, `comment`, `commit`, `push`.
- Deny-list patterns are supplied by an overlay at runtime via `overlay_fs.py`; base `tau` never hardcodes or names any overlay.
- If a target repository is public and the deny-list matches (or is configured as required but unreadable), the outbound action is refused.

### Hook Bridge Wiring
- `PreToolUse` on PR create, PR ready, and public outbound actions: runs Gates (a)–(d) **fail-closed** (non-zero exit blocks the tool call with an actionable diagnostic).
- `SessionStart`: runs `tau maturity report` for the area in play **fail-open** (if manifest/check errors or times out, logs a warning and never blocks session startup).
