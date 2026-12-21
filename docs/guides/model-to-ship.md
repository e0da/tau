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
2. **Model (right-sized to risk):**
   - **Level 1 (default):** Strict domain types + algebraic invariants in the spec → Hypothesis/Proptest property tests.
   - **Level 2 (stateful systems, channels, CI/release pipelines, concurrency):** Executable formal model (**Z3** SMT solver or **Quint**) verified via `mise run model:check` *before* freezing the spec; counterexamples become regression tests.
   - **Level 3 (critical Rust kernels):** `kani` / `miri` + fuzzing.
3. **ADR & Spec:** File consequential decisions as canonical ADR issues (`tau issue create owner/repo --kind adr ...`, see `docs/guides/git-and-github.md#issue-filing`) and record behavioral contracts in `docs/specs/` with `depends_on` links to the driving model.
4. **Red-Green Build (`gh stack`):** Slice work into small linear stacked branches (≤200–300 lines of logic). Observe failing tests first (`red-green`), test at deep module seams, and satisfy `mise run check` (≥90% `domain/` branch coverage).
5. **Independent Two-Axis Review & Maintainer Merge:** Run a cold independent review (`docs/guides/pr-review.md`), get its approving GitHub review on the PR, and hand off to the maintainer to set auto-merge on the merge point (agents never merge or set auto-merge).
6. **Corrective-Action Retro (Closed-Loop):** Convert any bug or agent miss into the strongest practical durable gate (`type/schema → executable gate/lint → test → doc rule`). A retro is never complete in chat alone: persist misses, landed gates, and queued follow-ups to `docs/retros/NNNN-<slug>.md` (and run `mise run docs:index`) before closing or handing off a session. A retro takes its number when its PR opens, so a gap in `docs/retros/` is a retro still in review: 0008 is in [#171](https://github.com/e0da/tau/pull/171).
