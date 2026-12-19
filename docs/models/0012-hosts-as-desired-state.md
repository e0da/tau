---
id: model-0012-hosts-as-desired-state
kind: model
status: active
title: Formal Model of Hosts as Desired State (TEP-8)
applies_to: repo
depends_on:
  - guide-model-to-ship
  - tep-8
evidence:
  - docs/models/hosts-as-desired-state/hosts_desired_state.qnt
  - docs/models/hosts-as-desired-state/hosts_desired_state_defects.qnt
  - py/tests/test_hosts_desired_state_model.py
---

# Formal Model of Hosts as Desired State (TEP-8)

Level 2 Quint model for `e0da/tau#559` (TEP-8: Hosts as Desired State).

- **Model:** [hosts_desired_state.qnt](hosts-as-desired-state/hosts_desired_state.qnt)
- **Seeded defects:** [hosts_desired_state_defects.qnt](hosts-as-desired-state/hosts_desired_state_defects.qnt)

## Scope & State Space

- **Host state (`live_state`, `desired_state`):** Maps over `KEYS = {"k_sleep", "k_hooks", "k_creds"}` with `PRIVILEGED_KEYS = {"k_sleep"}`. Tracks `apply_converged`, `consecutive_applies`, and `last_apply_changes`.
- **Role-key merge (`accepted_merges`):** Records role merge decisions enforcing non-empty guarantee reasons (`key -> reason`), refusal of undeclared same-key conflicts (including equal values), refusal of guaranteed-key overrides, and deduplicated set union for `packages` (REQ-7 / `#297`).
- **Execution & privilege discipline (`readonly_probes`, `op_history`):** Tracks `plan`, `check`, and `apply` executions with `used_privilege`, `password_stored_or_piped`, and `is_interactive`, plus read-only probe availability for every privileged key (REQ-5).
- **Failure classification & no-retry (`last_probe_failed`, `last_check_outcome`, `last_exit_code`, `retries_performed`, `failure_counts`, `opened_issues`):** Classifies probe outcomes into `Clean` (0), `Drift` (4), `ProbeFailed` (1), and `InvalidInput` (2). Zero retries on failure; repeating any classified failure cause twice opens an issue.
- **Unpushed-work detection (`unpushed_work_present`, `harness_event_available`, `event_trigger_fired`, `backstop_scan_fired`, `push_attempted_without_creds`, `push_failed_loud`):** Models event-first `SessionEnd` / `pre-push` triggers ahead of the scheduled backstop, plus loud failure on credential-less push.
- **`#551` completeness hook (`CANONICAL_COMPONENTS`, `manifest_components`):** Tracks the 9 canonical TEP-8 components: `host_cli`, `host_domain`, `ansible_driver`, `role_tau_checkout`, `role_git_credentials`, `role_harness_hooks`, `role_worker_color`, `role_unpushed_work`, `role_nightly_drift`.

## Transitions

| Action | Guards & Effects |
| --- | --- |
| `external_drift` | Resets a host key in `live_state`, clearing `apply_converged` and `consecutive_applies`. |
| `accept_role_merge` | Accepts a role merge only when `role_merge_allowed` holds (non-empty guarantee reasons, no undeclared or equal-value conflict, no guaranteed-key override, deduped package union). |
| `run_plan` | Logs an unprivileged `plan` without storing or piping passwords. |
| `run_check_ok` | Requires read-only probes for all privileged keys; runs unprivileged and reports `Clean` (0) or `Drift` (4). |
| `run_check_probe_failed` | Runs unprivileged with 0 retries, reports `ProbeFailed` (exit 1), increments classified `failure_counts`, and opens an issue when a cause reaches count ≥ 2. |
| `run_apply` | Requires interactive execution if privileged drift is present (REQ-5), converges `live_state` to `desired_state`, and records `last_apply_changes` (0 on consecutive apply, REQ-2). |
| `trigger_unpushed_event` | Marks `unpushed_work_present` and fires the event-first `SessionEnd` / `pre-push` trigger. |
| `run_unpushed_backstop` | Runs only after `event_trigger_fired` or when harness events are unavailable. |
| `attempt_credentialless_push` | Records a credential-less push attempt and fails loud (`push_failed_loud = true`). |

## Invariants

1. `inv_convergence_and_idempotency` — `apply` converges `live_state` to `desired_state`, and a consecutive second `apply` produces 0 changes (REQ-2).
2. `inv_role_conflict_and_guarantees` — Every accepted role merge has non-empty guarantee reasons, no undeclared same-key conflict (even on equal values), no guaranteed-key override, and deduplicated package union (REQ-7 / `#297`).
3. `inv_privilege_discipline` — Every privileged key has a read-only probe; `plan` and `check` never use privilege; no operation stores or pipes passwords; privileged `apply` runs only interactively (REQ-5).
4. `inv_failure_classification_and_no_retry` — Zero retries (`retries_performed == 0`); a failed probe is always `ProbeFailed` (exit 1), never `Drift` (4) or `Clean` (0); any classified failure cause occurring twice opens an issue.
5. `inv_event_first_unpushed_and_loud_push` — When harness events are available, event triggers fire before the scheduled backstop; credential-less pushes always fail loud.
6. `inv_completeness_551` — All 9 canonical TEP-8 components are tracked in `manifest_components`.

## Verification & Seeded-Defect Counterexamples

### Bounded Model-Checking Proof (Apalache)

```bash
quint verify --max-steps=6 --invariant=inv_all \
  docs/models/hosts-as-desired-state/hosts_desired_state.qnt
```

- **Checker:** Apalache `0.62.4` (`build: 7954daf`), 17 verification conditions generated by `VCGen`.
- **Depth:** `--max-steps=6` (also verified at `--max-steps=4` in 4854ms).
- **Result:** `The outcome is: NoError` — `[ok] No violation found (5999ms)`.

### Simulation & Seeded-Defect Counterexamples

```bash
quint run --max-samples=2000 --max-steps=20 --invariant=inv_all \
  docs/models/hosts-as-desired-state/hosts_desired_state.qnt
```

Result: `[ok] No violation found` across 2,000 traces (max 20 steps, 61ms).

Every invariant is proven load-bearing via concrete counterexamples in `hosts_desired_state_defects.qnt` (all 9 seeded defects verified by `py/tests/test_hosts_desired_state_model.py`):

| Seeded Defect Action | Violated Invariant | Result |
| --- | --- | --- |
| `step_defect_non_idempotent_second_apply` | `inv_convergence_and_idempotency` | `[violation] Found an issue` |
| `step_defect_undeclared_equal_value_conflict` | `inv_role_conflict_and_guarantees` | `[violation] Found an issue` |
| `step_defect_guaranteed_key_override` | `inv_role_conflict_and_guarantees` | `[violation] Found an issue` |
| `step_defect_unprivileged_check_uses_sudo` | `inv_privilege_discipline` | `[violation] Found an issue` |
| `step_defect_failed_probe_as_drift` | `inv_failure_classification_and_no_retry` | `[violation] Found an issue` |
| `step_defect_blind_retry_on_failure` | `inv_failure_classification_and_no_retry` | `[violation] Found an issue` |
| `step_defect_missing_issue_on_repeated_cause` | `inv_failure_classification_and_no_retry` | `[violation] Found an issue` |
| `step_defect_silent_credentialless_push` | `inv_event_first_unpushed_and_loud_push` | `[violation] Found an issue` |
| `step_defect_missing_canonical_component` | `inv_completeness_551` | `[violation] Found an issue` |
