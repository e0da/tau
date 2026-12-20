---
id: model-0014-classifier-ladder
kind: model
status: active
title: Formal Model of Self-Review Classifier Ladder and Declarative Classifier
applies_to: repo
depends_on:
  - guide-model-to-ship
evidence:
  - models/classifier_ladder/classifier_ladder.qnt
  - models/classifier_ladder/classifier_ladder_defects.qnt
  - py/tests/test_classifier_ladder_model.py
---

# Formal Model of Self-Review Classifier Ladder and Declarative Classifier

Unified Level 2 Quint model for `e0da/tau#554` (Self-Review Classifier Ladder) and `e0da/tau#507` (Declarative Classifier).

- **Model:** [classifier_ladder.qnt](../../models/classifier_ladder/classifier_ladder.qnt)
- **Seeded defects:** [classifier_ladder_defects.qnt](../../models/classifier_ladder/classifier_ladder_defects.qnt)

## Scope & State Space

- **Declarative classifier decisions (`decisions`):** Ports `#507` Z3 invariants to Quint over `ClassificationDecision` records (`confidence` — per-kind: uniform-rescaled for `choice`, center-MAD for `score`, `max(p_yes, 1 - p_yes)` for `noul` — `min_confidence`, `abstained`, `predicted`, `route_threshold`, `fallback_delegated`).
- **Calibration-gated rung evaluations (`rung_evals`):** Models deterministic and classifier rungs with `precision`, `recall`, `precision_bar` (floor `95`, overridable upward), `recall_bar` (floor `95`, overridable upward), `calibrated`, `abstained`, `blocked`, `advisory_warning`, `escalated_cold_review`, and `status`.
- **Deterministic-first execution (`det_ran`, `det_failed`, `classifier_invoked_this_run`, `backend_available`, `required_rung_unavailable`):** Enforces that deterministic rungs run before any classifier rung, halt on failure before invoking classifiers, and degrade explicitly to `unavailable`/`skipped` when no classifier backend (e.g., local OneJev) is reachable.
- **Content-hash cache (`cache_keys`, `cache_lookups`):** Models cache lookups keyed by `(content_hash, rule_hash, cache_scope)` across `SCOPES = {"public", "private_ring", "principal"}` with zero cross-scope contamination.
- **Pre-review head SHA binding (`current_head_sha`, `last_green_sha`, `ladder_green`, `pr_ready_granted`, `pr_ready_sha`):** Binds `tau pr ready` to an exact-SHA green ladder with zero unavailable/skipped required rungs.
- **`#551` completeness hook (`CANONICAL_COMPONENTS`, `manifest_components`):** Tracks all 7 canonical components: `classification_schemas`, `classification_domain`, `ladder_domain`, `onejev_adapter`, `content_hash_cache`, `ladder_app`, `ladder_cli`.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `push_new_commit` | Advances `current_head_sha`, resetting per-run flags, `ladder_green`, and `pr_ready_granted`. |
| `toggle_backend` | Toggles `backend_available` to model local classifier reachability changes. |
| `classify_decision` | Records a declarative classifier decision enforcing `abstained <=> confidence < min_confidence`, `abstained => predicted == "abstain"`, and `fallback_delegated <=> confidence < route_threshold`. |
| `run_deterministic_rung` | Runs deterministic checks first (fail-closed regardless of classifier backend availability). |
| `run_classifier_rung_online` | Requires `det_ran ∧ ¬det_failed ∧ backend_available`; blocks iff calibrated, `precision >= precision_bar >= 95`, `recall >= recall_bar >= 95`, not abstained, and flagged; abstention emits an advisory warning and escalates to cold review without blocking. |
| `run_classifier_rung_offline` | Requires `det_ran ∧ ¬det_failed ∧ ¬backend_available`; marks the rung `unavailable`/`skipped`, sets `required_rung_unavailable = true`, and never marks `ladder_green`. |
| `lookup_cache` | Checks `(content_hash, rule_hash, cache_scope)`: hits skip classifier invocation and return the exact same `cache_scope`; misses invoke the classifier and populate the key. |
| `request_pr_ready` | Grants `pr_ready_granted` for `current_head_sha` iff `ladder_green ∧ last_green_sha == current_head_sha ∧ ¬required_rung_unavailable`. |

## Invariants

1. `inv_abstention_and_fallback_soundness` — `abstained <=> confidence < min_confidence` (where `confidence` is per-kind: uniform-rescaled for `choice`, center-MAD for `score`, `max(p_yes, 1 - p_yes)` for `noul`), `abstained => predicted == "abstain"`, and `fallback_delegated <=> confidence < route_threshold`.
2. `inv_calibration_gated_blocking` — A classifier rung blocks iff it is calibrated, meets `precision >= precision_bar >= 95` and `recall >= recall_bar >= 95`, is confident (not abstained), and flagged; uncalibrated or below-bar rungs are strictly advisory; abstention never blocks and always emits an advisory warning plus cold-review escalation.
3. `inv_deterministic_first_ordering` — Deterministic rungs run before any classifier rung; a failing deterministic rung halts before invoking any classifier rung.
4. `inv_content_hash_cache_soundness` — Identical `(content_hash, rule_hash, cache_scope)` hits cache without re-invoking the classifier; misses invoke the classifier; `cache_scope` partitions (`public`, `private_ring`, `principal`) never cross-contaminate.
5. `inv_pre_review_head_sha_and_no_false_pass` — `tau pr ready` is refused unless the ladder is green for the exact `current_head_sha` and no required rung was `unavailable`/`skipped`.
6. `inv_completeness_551` — All 7 canonical components are tracked in `manifest_components`.

## Verification & Seeded-Defect Counterexamples

### Bounded Model-Checking Proof (Apalache)

```bash
quint verify --max-steps=5 --invariant=inv_all \
  models/classifier_ladder/classifier_ladder.qnt
```

- **Checker:** Apalache `0.62.4` (`build: 7954daf`), 12 verification conditions generated by `VCGen`.
- **Depth:** `--max-steps=5`.
- **Result:** `The outcome is: NoError` — `[ok] No violation found (4467ms)`.

### Simulation & Seeded-Defect Counterexamples

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  models/classifier_ladder/classifier_ladder.qnt
```

Result: `[ok] No violation found` across 2,000 traces (max 20 steps, 92ms).

Every invariant is proven load-bearing via concrete counterexamples in `classifier_ladder_defects.qnt` (all 10 seeded defects verified by `py/tests/test_classifier_ladder_model.py`):

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_abstain_mismatch` | `inv_abstention_and_fallback_soundness` | `[violation] Found an issue` |
| `step_defect_fallback_wrong_route` | `inv_abstention_and_fallback_soundness` | `[violation] Found an issue` |
| `step_defect_below_bar_blocks` | `inv_calibration_gated_blocking` | `[violation] Found an issue` |
| `step_defect_abstention_blocks` | `inv_calibration_gated_blocking` | `[violation] Found an issue` |
| `step_defect_classifier_before_det` | `inv_deterministic_first_ordering` | `[violation] Found an issue` |
| `step_defect_cache_cross_scope` | `inv_content_hash_cache_soundness` | `[violation] Found an issue` |
| `step_defect_cache_hit_reinvokes` | `inv_content_hash_cache_soundness` | `[violation] Found an issue` |
| `step_defect_stale_sha_pr_ready` | `inv_pre_review_head_sha_and_no_false_pass` | `[violation] Found an issue` |
| `step_defect_unavailable_false_pass` | `inv_pre_review_head_sha_and_no_false_pass` | `[violation] Found an issue` |
| `step_defect_missing_canonical_component` | `inv_completeness_551` | `[violation] Found an issue` |
