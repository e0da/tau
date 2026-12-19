---
id: model-0011-maturity-and-spine-gate
kind: model
status: active
title: Formal Model of Component Maturity and Spine Enforcement Gate
applies_to: repo
depends_on:
  - guide-model-to-ship
evidence:
  - docs/models/maturity-and-spine-gate/maturity_spine_gate.qnt
  - docs/models/maturity-and-spine-gate/maturity_spine_gate_defects.qnt
  - py/tests/test_maturity_spine_gate_model.py
---

# Formal Model of Component Maturity and Spine Enforcement Gate

Unified Level 2 Quint model for `e0da/tau#551` (Walking Skeleton with Maturity Metadata) and `e0da/tau#550` (PR & Outbound Enforcement Gate).

- **Model:** [maturity_spine_gate.qnt](maturity-and-spine-gate/maturity_spine_gate.qnt)
- **Seeded defects:** [maturity_spine_gate_defects.qnt](maturity-and-spine-gate/maturity_spine_gate_defects.qnt)

## Scope & State Space

The state machine unifies two coupled domains:

### Part (A) — Component Maturity & Completeness
- **Canonical component set:** `COMPONENTS = {"completeness", "manifest", "report", "gate"}`.
- **Manifest entries:** Each entry records only `id`, `system`, `node_path`, and evidence fields (`has_model`, `has_spec`, `has_tests`, `has_traces`, `mutation_score`, `ci_green_runs`, `evidence_fresh`).
- **Strictly computed outputs:** `level` (`stub → modeled → tested → proven`) and `confidence` (`0..100`) are **never hand-entered**; both are pure functions of evidence and recency:
  - `modeled`: `has_model ∧ has_spec`
  - `tested`: `modeled ∧ has_tests`
  - `proven`: `tested ∧ has_traces ∧ mutation_score ≥ 80 ∧ ci_green_runs ≥ 1`
  - `confidence`: additive score over model+spec (25), tests (25), model traces (15), mutation score (8 at ≥50 / 15 at ≥80), green CI runs (5 at ≥1 / 10 at ≥2), and recency (`evidence_fresh`: 10).

### Part (B) — PR & Outbound Gate (`#550` + `#551` Part 4)
- **Agents & PR units:** `AGENTS = {"agent_a", "agent_b"}`. PRs belong to a `unit_id` (1 `gh stack` = 1 PR unit) and transition `draft → ready → merged`.
- **Outbound events:** Public or non-public outbound actions across `{"issue", "pr", "comment", "commit", "push"}` checked against an overlay-supplied deny-list.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `update_evidence` | Monotonically adds evidence (model+spec, tests, traces, mutation score, CI green runs) or toggles recency for a component, recomputing `reported_level` and `reported_confidence`. |
| `create_pr` | Enforces Gate (a) (0 open draft units or joining existing draft stack unit), Gate (c) (deferral phrase requires maintainer quote), and Gate (d) (no public deny-list match). |
| `ready_pr` | Transitions a `draft` PR to `ready` when Gate (a) (≤1 draft unit, or oldest/downstack unit if draining a pileup), Gate (b) (linked model+spec+completeness for runtime code, or valid stateless Level-1 exemption), Gate (c), and Gate (d) all hold. |
| `merge_pr` | Transitions any `ready` PR to `merged`. |
| `publish_outbound` | Enforces Gate (d) fail-closed: any `target_public` event with `deny_list_match` is refused. |

## Invariants

1. `inv_completeness` — Every modeled component in `COMPONENTS` has a manifest entry and an existing node in `existing_nodes`.
2. `inv_exact_level_soundness` — Every component's `reported_level` equals `computed_level(e)` and is the exact highest level whose evidence obligations are met.
3. `inv_confidence_monotonicity` — `reported_confidence` equals `computed_confidence(e)` and adding any evidence or marking evidence fresh never decreases confidence.
4. `inv_max_one_draft_unit` — Every agent has at most 1 open `draft` PR unit (`gh stack` = 1 unit).
5. `inv_deadlock_free` — Whenever an agent has a `draft` PR passing Gates (b), (c), and (d), at least one `draft` PR for that agent is eligible to transition to `ready` (via the oldest/downstack unit).
6. `inv_gate_b_runtime_spine` — No unmodeled or incomplete runtime-code PR reaches `ready` or `merged`.
7. `inv_gate_b_no_stateful_exemption` — Stateful subsystems never receive a Level-1 exemption.
8. `inv_gate_c_no_unquoted_deferral` — No PR contains scope-deferring wording without an attributed maintainer quote.
9. `inv_gate_d_outbound_deny_filter` — No public-repo PR or outbound event (`issue`, `pr`, `comment`, `commit`, `push`) matching the deny-list is allowed.

## Verification & Seeded-Defect Counterexamples

Run the model:

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  docs/models/maturity-and-spine-gate/maturity_spine_gate.qnt
```

Result: `[ok] No violation found` across 2,000 traces (max 20 steps).

Every invariant is proven load-bearing via a concrete counterexample in `maturity_spine_gate_defects.qnt`:

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_missing_component` | `inv_completeness` | `[violation] Found an issue` |
| `step_defect_overstated_level` | `inv_exact_level_soundness` | `[violation] Found an issue` |
| `step_defect_hand_entered_confidence` | `inv_confidence_monotonicity` | `[violation] Found an issue` |
| `step_defect_two_draft_deadlock` | `inv_max_one_draft_unit` | `[violation] Found an issue` |
| `step_defect_two_draft_deadlock` | `inv_deadlock_free` | `[violation] Found an issue` |
| `step_defect_unmodeled_runtime_ready` | `inv_gate_b_runtime_spine` | `[violation] Found an issue` |
| `step_defect_stateful_l1_exemption` | `inv_gate_b_no_stateful_exemption` | `[violation] Found an issue` |
| `step_defect_unquoted_deferral` | `inv_gate_c_no_unquoted_deferral` | `[violation] Found an issue` |
| `step_defect_public_outbound_leak` | `inv_gate_d_outbound_deny_filter` | `[violation] Found an issue` |
