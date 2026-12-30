---
id: guide-model-to-ship
kind: guide
status: active
title: Model-to-Ship Delivery Spine
applies_to: repo
depends_on:
  - adr-0003
  - principle-engineering
  - standard-testing-and-ci
  - guide-pr-review
---

# Model-to-Ship Delivery Spine

> Terms updated by TEP-3 (#209): archetype → package kind, substrate → runtime, `docs/adr/` → `docs/adrs/`.

Every non-trivial feature, package, or infrastructure change follows this causal spine:

```text
Grill -> Model -> ADR / Spec -> Red-Green Build -> Independent Review -> Guarded Merge -> Corrective-Action Retro
```

## Policy Algebra & Context-Budgeted Model Slicing

When modeling or inspecting system constraints, do **not** load all of `schemas/` into context at once:

- **Policy algebra (`schemas/policy_algebra.cue`):** Defines composable traits, archetypes, `guaranteed: true` invariants, and closed `#Exemption` schemas.
- **Definitions vs. instances:** Reusable CUE definitions live in `schemas/system_model_defs.cue`; concrete repository/system instances live in `schemas/system_model.cue`.
- **Slice before reading:** Use `tau model get --slice <target> --budget <N>` to extract only the relevant subgraph within a token/line budget before editing or verifying.

## Stages

1. **Grill & Classify:** Confirm public vs. private visibility, reuse of existing `tau` modules, package kind (`script`/`tool`/`service`), runtime rationale, and **Ideal → Balanced** trade-offs. Update `GLOSSARY.md` if new terms appear.
2. **Model (right-sized to risk).** Choose evidence by property class and check behavioral models before freezing the spec. Turn counterexamples into regression tests.
3. **ADR & Spec:** File consequential decisions as canonical ADR issues (`tau issue create owner/repo --kind adr ...`, see `docs/guides/git-and-github.md#issue-filing`) and record behavioral contracts in `docs/specs/` with `depends_on` links to the driving model.
4. **Red-Green Build (`gh stack`):** Slice work into small linear stacked branches (≤200–300 lines of logic). Observe failing tests first (`red-green`), test at deep module seams, and satisfy `mise run check` (≥90% `domain/` branch coverage).
5. **Independent Review & Maintainer Merge:** [Route the live draft by review tier](pr-review.md#route-the-review), attach a head-bound `tau.verdict_record.v1` verdict record (#535) with required Axis 3 falsification evidence (#668), and collect the required independent verdicts on the current head. Hand the verified merge point to the maintainer, who owns merge and auto-merge.
6. **Corrective-Action Retro (Closed-Loop):** Convert any bug or agent miss into the strongest practical durable gate (`type/schema → executable gate/lint → test → doc rule`). A retro is never complete in chat alone: persist misses, landed gates, and queued follow-ups to `docs/retros/NNNN-<slug>.md` (and run `mise run docs:index`) before closing or handing off a session. A retro takes its number when its PR opens, so a gap in `docs/retros/` is a retro still in review: 0008 is in [#171](https://github.com/e0da/tau/pull/171).

## Verification tiers by property class

| Evidence kinds | Canonical tools | Property class | Bridge |
|---|---|---|---|
| Structural and policy contracts | CUE, static types and boundary checks, database constraints and PostgreSQL RLS | Schema, placement and tenant isolation | JSON Schema exports, snapshots and CUE–Quint type parity |
| Behavioral state machines and fault containment | Quint with the Rust evaluator and Apalache | Safety, liveness, concurrency and seeded defects | Replay ITF traces against Python and Elixir implementations |
| Unbounded inductive and algebraic proofs | Targeted Lean 4 proofs | Universal properties such as lattice laws, SemVer monotonicity and inductive protocol safety | Record `lean_proved` in the system model |
| Design-to-code acceptance | BDD `.feature` specifications and characterization tests | User-visible contracts and preserved behavior | Exercise application entrypoints and retain counterexamples as regressions |
| Code-level falsification and drift | Property-based testing, mutation testing and `tau model drift` | Implementation faithfulness, test non-vacuity and model-code convergence | Supply evidence for assurance claims and defeaters |

The system model records evidence kinds in `#EvidenceLevel`. Rust simulation provides bounded samples. Apalache checks bounded symbolic obligations, and Lean 4 can discharge unbounded obligations.

SMT remains available through Apalache, `lean-smt` and policy-equivalence analysis. The standalone Python `z3-solver` dependency is retired.
