// Seeded defects for docs/models/hosts-as-desired-state/hosts_desired_state.qnt
// Proves every invariant is load-bearing by producing a concrete counterexample.

module hosts_desired_state_defects {
  import hosts_desired_state.* from "./hosts_desired_state"

  // Defect 1: Non-idempotent second apply (violates inv_convergence_and_idempotency)
  action step_defect_non_idempotent_second_apply = any {
    step,
    all {
      consecutive_applies >= 1,
      live_state' = desired_state,
      desired_state' = desired_state,
      apply_converged' = true,
      consecutive_applies' = consecutive_applies + 1,
      last_apply_changes' = 1,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    },
  }

  // Defect 2: Undeclared equal-value conflict slip (violates inv_role_conflict_and_guarantees)
  action step_defect_undeclared_equal_value_conflict = any {
    step,
    val bad: RoleMergeRecord = {
      guarantee_reason_nonempty: true,
      undeclared_conflict: false,
      equal_value_undeclared_conflict: true,
      guaranteed_key_overridden: false,
      role1_pkgs: Set("git"),
      role2_pkgs: Set("uv"),
      merged_pkgs: Set("git", "uv"),
    }
    all {
      accepted_merges' = accepted_merges.union(Set(bad)),
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    },
  }

  // Defect 3: Guaranteed-key override slip (violates inv_role_conflict_and_guarantees)
  action step_defect_guaranteed_key_override = any {
    step,
    val bad: RoleMergeRecord = {
      guarantee_reason_nonempty: true,
      undeclared_conflict: false,
      equal_value_undeclared_conflict: false,
      guaranteed_key_overridden: true,
      role1_pkgs: Set("git"),
      role2_pkgs: Set("uv"),
      merged_pkgs: Set("git", "uv"),
    }
    all {
      accepted_merges' = accepted_merges.union(Set(bad)),
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    },
  }

  // Defect 4: Unprivileged check using sudo (violates inv_privilege_discipline)
  action step_defect_unprivileged_check_uses_sudo = any {
    step,
    val bad: OpLog = {
      op: "check",
      used_privilege: true,
      password_stored_or_piped: false,
      is_interactive: false,
    }
    all {
      op_history' = op_history.union(Set(bad)),
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    },
  }

  // Defect 5: Failed probe reported as Drift (violates inv_failure_classification_and_no_retry)
  action step_defect_failed_probe_as_drift = any {
    step,
    all {
      last_probe_failed' = true,
      last_check_outcome' = "Drift",
      last_exit_code' = 4,
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    },
  }

  // Defect 6: Blind retry on failure (violates inv_failure_classification_and_no_retry)
  action step_defect_blind_retry_on_failure = any {
    step,
    all {
      retries_performed' = retries_performed + 1,
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    },
  }

  // Defect 7: Missing issue open on repeated failure cause (violates inv_failure_classification_and_no_retry)
  action step_defect_missing_issue_on_repeated_cause = any {
    step,
    all {
      failure_counts' = failure_counts.put("probe_error", 2),
      opened_issues' = opened_issues.exclude(Set("probe_error")),
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      retries_performed' = retries_performed,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    },
  }

  // Defect 8: Silent credential-less push (violates inv_event_first_unpushed_and_loud_push)
  action step_defect_silent_credentialless_push = any {
    step,
    all {
      push_attempted_without_creds' = true,
      push_failed_loud' = false,
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      manifest_components' = manifest_components,
    },
  }

  // Defect 9: Missing canonical component in #551 manifest (violates inv_completeness_551)
  action step_defect_missing_canonical_component = any {
    step,
    all {
      manifest_components' = manifest_components.exclude(Set("role_nightly_drift")),
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      op_history' = op_history,
      last_probe_failed' = last_probe_failed,
      last_check_outcome' = last_check_outcome,
      last_exit_code' = last_exit_code,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts,
      opened_issues' = opened_issues,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
    },
  }
}
