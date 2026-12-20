---
id: standard-modeling
kind: standard
status: active
title: Quint Modeling Standard and Verification Ladder
applies_to: repo
depends_on:
  - guide-model-to-ship
  - principle-engineering
---

# Standard: Quint Modeling & Verification Ladder

Every behavioral model in `tau` and its overlays follows one uniform layout, reuses shared pure libraries from `models/spells/`, and reports honest, CI-derived verification claims. This prepares every model to climb the **Quint → Veil 2.0 → Lean 4** verification ladder without rewriting structure or terminology.

## 1. The 4-Axis Verification Map

Every registered model in `schemas/models.cue` is evaluated along four orthogonal axes:

1. **Property Class:** What is proved — safety invariants (`inv_*`), 3-part `#FailureMode` fault-containment proofs (unguarded defect breaks invariant, mitigated action preserves invariant, non-vacuous progress witness), liveness/progress properties, or algebraic laws.
2. **Design-to-Code Bridge:** How the model binds to executable code — CUE schema parity (`parity` bindings), ITF trace replay drivers (`itf_drivers`), `conformance_bridge` test suites, or explicitly marked `exploratory: true` when no code binding exists yet.
3. **CI-Derived Evidence Strength:** Honest claim level recorded in `schemas/models.cue` (`#ModelStatus`), derived from what CI actually runs:
   - `prose-only`: Design doc only; no executable Quint spec yet.
   - `simulated`: Random/guided simulation via `quint run` / `quint test`.
   - `model_checked`: Exhaustive finite-state model checking (e.g., Apalache / TLC).
   - `bounded_symbolic`: Bounded symbolic verification (e.g., Apalache SMT).
   - `inductive`: Inductive invariant proof (e.g., Veil 2.0 / Apalache inductive check).
   - `lean_proved`: Machine-checked theorem in Lean 4.
   - `verified`: Legacy umbrella status for models with CI-verified invariants (being refined into the specific levels above).
4. **GSN Claims & Defeaters:** Goal Structuring Notation claims backed by CI evidence, with explicit defeaters (bounded domains, abstraction assumptions, or unmodeled environment faults) documented in the model doc.

## 2. Uniform Quint Layout & Tropes

### Shared Pure Libraries (`models/spells/`)
- Reusable pure helpers and domain types live in `models/spells/*.qnt`:
  - `basic_spells.qnt` (`module basic_spells`): pure set/int/map/list helpers (`setAdd`, `setRemove`, `require`, `maxInt`, `minInt`, `mapGetOr`, `listContains`).
  - `tau_primitives.qnt` (`module tau_primitives`): domain types aligned 1-to-1 with `schemas/vocabulary.cue` (`Verdict3` + Strong Kleene `k3_and`/`k3_or`/`k3_not`, `StoreRole`, `StoreScope`, `ReviewVerdict`, `ChangeKind`, plus `can_reclaim_lease`, `cas_succeeds`, `is_monotonic_advance`).
  - `fault_spells.qnt` (`module fault_spells`): pure helpers for 3-part `#FailureMode` fault-containment proofs (`progress_reached`, `invariant_preserved`).
- Every spell file MUST:
  - Contain only `pure def`, `pure val`, `type`, and `run` unit tests (zero `var` state).
  - Document every exported definition with `///` docstrings.
  - Include at least one `run` test verified by `quint test`.
- Overlays consume `tau`'s packaged spells via `tau.testing.quint.quint_spells_dir()` and MUST NOT vendor duplicate copies (enforced by `find_vendored_spell_duplicates`).

### Domain Models (`models/<slug>/`)
- **Primary spec:** `models/<slug>/<slug>.qnt` declaring `module <slug>` (parametrized `const` core + concrete bounded instance module when parameterized).
- **Fault-containment spec:** `models/<slug>/<slug>_defects.qnt` declaring `module <slug>_defects` (3-part `#FailureMode` proofs: unguarded defect action, mitigated action, and non-vacuous progress witness).
- **Registry binding:** Every `.qnt` file under `models/<slug>/` MUST be registered in `schemas/models.cue` via `qnt`, `defects_qnt`, or `modules`. Orphaned `.qnt` files fail `python -m tau_dev.models_lint --check`.

## 3. Executable CI Enforcement

Run `uv --directory py run python -m tau_dev.models_lint --check` (and `uv --directory py run python -m tau_dev.models_coverage --check`) to enforce:
- Zero orphaned `.qnt` files outside `models/spells/`.
- Uniform `module <slug>_defects` declarations in `*_defects.qnt`.
- `///` docstrings and at least one `run` test in every `models/spells/*.qnt`.
- Zero vendored duplicates of `models/spells/*.qnt` anywhere under `models/`.
