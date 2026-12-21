---
id: standard-adversarial-review-and-stack
kind: standard
status: active
title: Adversarial Red-Team Review (Axis 3) and Balance-Trunk Peel-Down Stack Model
applies_to: repo
depends_on:
  - guide-pr-review
  - guide-git-and-github
  - standard-defensive-code
  - standard-testing-and-ci
---

# Standard: Adversarial Red-Team Review (Axis 3) & Balance-Trunk Peel-Down Stack Model

Green CI and Two-Axis Review catch mechanical defects, spec drift, and unrequested defensive code, but can still miss deployment mismatches, hostile inputs, crash/replay bugs, trust-boundary leaks, and vacuous tests. This standard formalizes **Axis 3: Adversarial / Red-Team Review** within a four-stage heterogeneous review decision graph, and defines the **Balance-Trunk Peel-Down Stack Model** so parallel agent velocity stays decoupled from linear merge cadence.

## 1. Four-Stage Heterogeneous Review Decision Graph

Review is structured as four stages (always qualified as **Review Stage** so they never collide with overlay planning stages):

1. **Review Stage 0 — Deterministic / Tool Compute (Zero LLM):**
   - Formatting, linting, strict type checking, import-boundary contracts, CUE schema vetting, `tau model drift`, secret scanning (`gitleaks`), workflow linting (`actionlint`, `zizmor`), Quint invariants with seeded defect witnesses, and diff-scoped mutation testing.
   - **Permanent Ratchet:** Anything mechanically decidable graduates permanently out of LLM review into Review Stage 0.
2. **Review Stage 1 — Surface-Aware Routing:**
   - Deterministically maps touched repository paths and `schemas/system_model.cue` subjects (`processes`, `stores`, `surfaces`, `behaviors`, `claims`, `backing_services`, `trust_boundaries`) to a review tier and the required Attack Lenses (`py/tau/domain/attack_lenses.py`).
   - Takes the target repository's `TrustBoundarySpec.allowed_harnesses` policy as a mandatory input; cross-model pairing never crosses a trust boundary.
3. **Review Stage 2 — Orthogonal, Narrow-Scope Review Lenses (1 vs. N Splitting Policy):**
   - **Tier 0 (`tier_0` — generated or tiny doc-only tweak):** Review Stage 0 deterministic gates only (optional single sanity pass).
   - **Tier 1 (`tier_1` — small, single-surface, low-risk diff with zero high-risk surfaces):** One combined reviewer covering Axis 1 (Spec & Intent Alignment) and Axis 2 (Standards & Deep Correctness).
   - **Tier 2 (`tier_2` — medium/large diff OR touches >=1 high-risk surface such as deployment artifacts, ingress, stores/concurrency, security/trust boundaries, CI workflows, or schemas):** Parallel fan-out to narrow-scope, context-isolated lenses fed only their relevant CUE model slice:
     - Correctness & System Fit (Axis 1)
     - Verification & Defenses (Axis 2)
     - Security, Cryptography & Trust Boundary (audited against `schemas/security_model.cue`)
     - Adversarial / Red-Team Reality (Axis 3, executing the selected Attack Lenses below)
     - Surface Specialists (path-triggered, e.g. UI/Design System or Model Integrity)
4. **Review Stage 3 — Deterministic K3 Aggregation (Zero LLM Voting):**
   - Every tool and lens emits `{Pass, Fail, Abstain}` plus structured findings.
   - Kleene three-valued (`K3`) `Fail`-dominance aggregates the final verdict and short-circuits or cancels expensive in-flight work on any deterministic failure.

## 2. Axis 3: The Five Named Attack Lenses

`py/tau/domain/attack_lenses.py` deterministically selects the required Attack Lenses from touched paths and bound `SystemModel` subjects:

| Lens ID | Name | Core Adversarial Question | Primary Triggers |
| :--- | :--- | :--- | :--- |
| `deployment_reality` | Deployment Reality | Does it boot and run cleanly in the actual production artifact (container image, Homebrew formula, wheel/sdist tarball, release packaging) with zero dev-only binaries or workspace-relative paths? | `process.*` subjects, `Dockerfile` / container files, packaging manifests (`pyproject.toml`, `mix.exs`, `Cargo.toml`, `mise.toml`), `.github/workflows/`, `entrypoints/`, `composition/` |
| `hostile_input` | Hostile Input & Type Confusion | How does it behave under bracketed query params (`?x[]=1`), int64 overflows, truncated JSONL/UTF-8, null/empty/oversized payloads, or path traversal (`../`)? | `surface.*` subjects (`http`, `web`, `cli`, `harness_hook`, `git_hook`), `schemas/`, `entrypoints/`, `adapters/`, parser/router/decoder paths |
| `concurrency_crash_replay` | Concurrency, Crash, Replay & Poison Pill | What fails under simultaneous processes, mid-flight crash at step `k`, duplicate deliveries, out-of-order events, or an index-0 malformed record causing head-of-line blocking? | `store.*` subjects, service/daemon/supervised `process.*`, relational DB / message bus backing services, safety/liveness claims, outbox/journal/bus/migration/stack/peel/lock paths |
| `security_trust_boundary` | Security, Trust-Boundary & Secret Isolation | Can an actor perform cross-domain writes, escalate capabilities, sprawl credentials, bypass tenant RLS, violate vault custody, or leak private data across the public repository boundary? | `backing.host_vault` / fleet stores, HTTP/web/hook surfaces, hyperproperty & trust-boundary/sovereignty/public-boundary claims, `.github/workflows/`, `schemas/security_model.cue`, auth/vault/secret/policy/gate paths |
| `silent_fallback_tautology` | Silent Fallback, Stub & Tautology | Can a broken implementation pass every new test, did a test mock away the real bug or weaken a check, or does a silent fallback/stub mask a real failure? | `behavior.*` subjects, claims with open defeaters or evidence gaps, test suites, `models/`, `domain/`, gate/audit/lint/verifier paths |

## 3. Mandatory Falsification Evidence Rule

An Axis 3 adversarial reviewer **must never rubber-stamp `"LGTM"`**. Every Axis 3 review verdict must provide one of:

1. **A concrete break or counterexample:** Citing `path:line`, the triggering input or failure schedule, and the violated invariant (ranked as a **Blocker**).
2. **Recorded falsification attempts (when issuing `Pass`):** At least **2–3 concrete attack hypotheses** actually attempted against the diff, naming the target lens, hypothesis, and specific reason the code resisted each attack.

Empty, generic, or single-line approvals without falsification evidence are rejected as incomplete.

## 4. Heterogeneous Model Diversity & Trust-Boundary Isolation

- Within the target repository's `TrustBoundarySpec.allowed_harnesses`, pair a distinct model or harness for Axis 3 red-team review than the one that authored the diff, reducing correlated single-model blind spots.
- If a trust boundary permits only a single harness, diversity is achieved via a distinct model or isolated adversarial prompt within that allowed harness; review tooling **must never** route code to a harness outside `allowed_harnesses`.

## 5. Permanent Ratchet

Every real bug class discovered by Axis 3 review must be promoted in the same or an immediate follow-up branch into at least one deterministic Review Stage 0 check:

- A negative-conformance fixture or regression test (reproducing the counterexample before fixing it),
- A seeded defect witness in a Quint model (`*_defects.qnt`), or
- An executable lint, import-boundary, or `ast-grep` rule.

## 6. Balance-Trunk Peel-Down Stack Model

To keep parallel agent velocity high without violating `claim.single_active_stack` or creating merge conflicts on `main`, integration and merge cadence are separated into two distinct structures:

```text
parallel builders ──► balance trunk (continuous CI reconciliation)
                              │
                              │  atomic peel (<=200–300 LOC slices)
                              ▼
                     peel-down stack tail (single linear gh stack ──► main)
```

### Core Invariants

1. **Single Linear Peel-Down Tail:** At most one active PR stack targets `main` at a time (`inv_single_active_stack`). The balance trunk never opens a competing PR directly against `main`.
2. **Continuous Upstack Reconciliation:** Parallel builders land and reconcile their work on the shared balance trunk under continuous CI, resolving cross-slice conflicts upstack before peeling.
3. **Monotonic Peel-Down:** Each peel extracts a cohesive, independently reviewable slice onto the top of the linear peel-down tail (`tau git peel` / `py/tau/domain/git_peel.py`), strictly decreasing the remaining unpeeled diff between the balance trunk and the peel-down tail.
4. **Zero Orphan Drift:** Whenever the bottom PR of the peel-down tail merges to `main`, the remaining peel-down tail retargets onto `main` and the balance trunk rebases onto `main` (e.g., via `tau git peel sync`), ensuring zero duplicated or orphaned commits between the balance trunk and `main`.
