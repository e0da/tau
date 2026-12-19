// Level 2 Quint Model: TEP-8 Hosts as Desired State (e0da/tau#559)
//
// Models:
//   (1) Host desired-state convergence & idempotency (REQ-2)
//   (2) Role-key conflict & guarantee rules (REQ-7 / #297)
//   (3) Privileged vs unprivileged execution & read-only probes (REQ-5)
//   (4) Failure classification, zero retries, failed probe != drift, repeated-cause issue opening
//   (5) Event-first unpushed-work detection & loud credential-less push failure
//   (6) #551 canonical 9-component completeness hook

module hosts_desired_state {
  // -------------------------------------------------------------------------
  // Constants & Types
  // -------------------------------------------------------------------------

  pure val KEYS: Set[str] = Set("k_sleep", "k_hooks", "k_creds")
  pure val PRIVILEGED_KEYS: Set[str] = Set("k_sleep")
  pure val FAILURE_CAUSES: Set[str] = Set("probe_error", "ssh_unreachable", "push_auth_failed")

  pure val CANONICAL_COMPONENTS: Set[str] = Set(
    "host_cli",
    "host_domain",
    "ansible_driver",
    "role_tau_checkout",
    "role_git_credentials",
    "role_harness_hooks",
    "role_worker_color",
    "role_unpushed_work",
    "role_nightly_drift"
  )

  type OpLog = {
    op: str,                      // "plan" | "check" | "apply"
    used_privilege: bool,
    password_stored_or_piped: bool,
    is_interactive: bool,
  }

  type RoleMergeRecord = {
    guarantee_reason_nonempty: bool,
    undeclared_conflict: bool,
    equal_value_undeclared_conflict: bool,
    guaranteed_key_overridden: bool,
    role1_pkgs: Set[str],
    role2_pkgs: Set[str],
    merged_pkgs: Set[str],
  }

  // -------------------------------------------------------------------------
  // Pure helpers
  // -------------------------------------------------------------------------

  pure def diff_count(live: str -> str, desired: str -> str): int =
    KEYS.filter(k => live.get(k) != desired.get(k)).size()

  pure def has_privileged_drift(live: str -> str, desired: str -> str): bool =
    PRIVILEGED_KEYS.exists(k => live.get(k) != desired.get(k))

  pure def role_merge_allowed(r: RoleMergeRecord): bool =
    and {
      r.guarantee_reason_nonempty,
      not(r.undeclared_conflict),
      not(r.equal_value_undeclared_conflict),
      not(r.guaranteed_key_overridden),
      r.merged_pkgs == r.role1_pkgs.union(r.role2_pkgs),
    }

  // -------------------------------------------------------------------------
  // State variables
  // -------------------------------------------------------------------------

  var live_state: str -> str
  var desired_state: str -> str
  var apply_converged: bool
  var consecutive_applies: int
  var last_apply_changes: int

  var accepted_merges: Set[RoleMergeRecord]

  var readonly_probes: str -> bool
  var op_history: Set[OpLog]

  var last_probe_failed: bool
  var last_check_outcome: str     // "Clean" | "Drift" | "ProbeFailed" | "InvalidInput"
  var last_exit_code: int         // 0 | 4 | 1 | 2
  var retries_performed: int
  var failure_counts: str -> int
  var opened_issues: Set[str]

  var unpushed_work_present: bool
  var harness_event_available: bool
  var event_trigger_fired: bool
  var backstop_scan_fired: bool
  var push_attempted_without_creds: bool
  var push_failed_loud: bool

  var manifest_components: Set[str]

  // -------------------------------------------------------------------------
  // Init
  // -------------------------------------------------------------------------

  action init = all {
    live_state' = Map("k_sleep" -> "off", "k_hooks" -> "off", "k_creds" -> "off"),
    desired_state' = Map("k_sleep" -> "on", "k_hooks" -> "on", "k_creds" -> "on"),
    apply_converged' = false,
    consecutive_applies' = 0,
    last_apply_changes' = 0,
    accepted_merges' = Set(),
    readonly_probes' = Map("k_sleep" -> true, "k_hooks" -> true, "k_creds" -> true),
    op_history' = Set(),
    last_probe_failed' = false,
    last_check_outcome' = "Clean",
    last_exit_code' = 0,
    retries_performed' = 0,
    failure_counts' = Map("probe_error" -> 0, "ssh_unreachable" -> 0, "push_auth_failed" -> 0),
    opened_issues' = Set(),
    unpushed_work_present' = false,
    harness_event_available' = true,
    event_trigger_fired' = false,
    backstop_scan_fired' = false,
    push_attempted_without_creds' = false,
    push_failed_loud' = false,
    manifest_components' = CANONICAL_COMPONENTS,
  }

  // -------------------------------------------------------------------------
  // Actions
  // -------------------------------------------------------------------------

  // External drift occurs on a host key (e.g., OS update resets pmset)
  action external_drift = {
    nondet k = oneOf(KEYS)
    all {
      live_state' = live_state.put(k, "off"),
      desired_state' = desired_state,
      apply_converged' = false,
      consecutive_applies' = 0,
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
      manifest_components' = manifest_components,
    }
  }

  // Validate and accept a role merge (REQ-7 / #297)
  action accept_role_merge = {
    val rec: RoleMergeRecord = {
      guarantee_reason_nonempty: true,
      undeclared_conflict: false,
      equal_value_undeclared_conflict: false,
      guaranteed_key_overridden: false,
      role1_pkgs: Set("git", "uv"),
      role2_pkgs: Set("uv", "jq"),
      merged_pkgs: Set("git", "uv", "jq"),
    }
    all {
      role_merge_allowed(rec),
      accepted_merges' = accepted_merges.union(Set(rec)),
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
    }
  }

  // tau host plan: always unprivileged, never stores/pipes passwords
  action run_plan = {
    val entry: OpLog = {
      op: "plan",
      used_privilege: false,
      password_stored_or_piped: false,
      is_interactive: false,
    }
    all {
      op_history' = op_history.union(Set(entry)),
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
    }
  }

  // tau host check (probes succeed): unprivileged, reports Clean (0) or Drift (4)
  action run_check_ok = {
    val drifted = diff_count(live_state, desired_state) > 0
    val outcome = if (drifted) "Drift" else "Clean"
    val code = if (drifted) 4 else 0
    val entry: OpLog = {
      op: "check",
      used_privilege: false,
      password_stored_or_piped: false,
      is_interactive: false,
    }
    all {
      PRIVILEGED_KEYS.forall(k => readonly_probes.get(k)),
      op_history' = op_history.union(Set(entry)),
      last_probe_failed' = false,
      last_check_outcome' = outcome,
      last_exit_code' = code,
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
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
    }
  }

  // tau host check (probe fails): ProbeFailed (exit 1), 0 retries, opens issue on 2nd occurrence
  action run_check_probe_failed = {
    nondet cause = oneOf(FAILURE_CAUSES)
    val new_count = failure_counts.get(cause) + 1
    val new_issues = if (new_count >= 2) opened_issues.union(Set(cause)) else opened_issues
    val entry: OpLog = {
      op: "check",
      used_privilege: false,
      password_stored_or_piped: false,
      is_interactive: false,
    }
    all {
      op_history' = op_history.union(Set(entry)),
      last_probe_failed' = true,
      last_check_outcome' = "ProbeFailed",
      last_exit_code' = 1,
      retries_performed' = retries_performed,
      failure_counts' = failure_counts.put(cause, new_count),
      opened_issues' = new_issues,
      live_state' = live_state,
      desired_state' = desired_state,
      apply_converged' = apply_converged,
      consecutive_applies' = consecutive_applies,
      last_apply_changes' = last_apply_changes,
      accepted_merges' = accepted_merges,
      readonly_probes' = readonly_probes,
      unpushed_work_present' = unpushed_work_present,
      harness_event_available' = harness_event_available,
      event_trigger_fired' = event_trigger_fired,
      backstop_scan_fired' = backstop_scan_fired,
      push_attempted_without_creds' = push_attempted_without_creds,
      push_failed_loud' = push_failed_loud,
      manifest_components' = manifest_components,
    }
  }

  // tau host apply: converges live_state to desired_state; privileged only when interactive
  action run_apply = {
    nondet interactive = oneOf(Set(true, false))
    val needs_priv = has_privileged_drift(live_state, desired_state)
    val changes = diff_count(live_state, desired_state)
    val entry: OpLog = {
      op: "apply",
      used_privilege: needs_priv,
      password_stored_or_piped: false,
      is_interactive: interactive,
    }
    all {
      // Privileged apply requires an interactive human session (REQ-5)
      not(needs_priv) or interactive,
      live_state' = desired_state,
      desired_state' = desired_state,
      apply_converged' = true,
      consecutive_applies' = consecutive_applies + 1,
      last_apply_changes' = changes,
      op_history' = op_history.union(Set(entry)),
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
    }
  }

  // Unpushed work appears; SessionEnd / pre-push event fires first
  action trigger_unpushed_event = all {
    unpushed_work_present' = true,
    event_trigger_fired' = true,
    harness_event_available' = harness_event_available,
    backstop_scan_fired' = backstop_scan_fired,
    push_attempted_without_creds' = push_attempted_without_creds,
    push_failed_loud' = push_failed_loud,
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
    manifest_components' = manifest_components,
  }

  // Scheduled backstop runs only after event trigger or when harness events are unavailable
  action run_unpushed_backstop = all {
    event_trigger_fired or not(harness_event_available),
    backstop_scan_fired' = true,
    unpushed_work_present' = unpushed_work_present,
    harness_event_available' = harness_event_available,
    event_trigger_fired' = event_trigger_fired,
    push_attempted_without_creds' = push_attempted_without_creds,
    push_failed_loud' = push_failed_loud,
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
    manifest_components' = manifest_components,
  }

  // Credential-less push fails loud
  action attempt_credentialless_push = all {
    push_attempted_without_creds' = true,
    push_failed_loud' = true,
    unpushed_work_present' = unpushed_work_present,
    harness_event_available' = harness_event_available,
    event_trigger_fired' = event_trigger_fired,
    backstop_scan_fired' = backstop_scan_fired,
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
    manifest_components' = manifest_components,
  }

  action step = any {
    external_drift,
    accept_role_merge,
    run_plan,
    run_check_ok,
    run_check_probe_failed,
    run_apply,
    trigger_unpushed_event,
    run_unpushed_backstop,
    attempt_credentialless_push,
  }

  // -------------------------------------------------------------------------
  // Invariants
  // -------------------------------------------------------------------------

  // (1) Host desired-state convergence & idempotency (REQ-2)
  val inv_convergence_and_idempotency = and {
    apply_converged implies (live_state == desired_state),
    (consecutive_applies >= 2) implies (last_apply_changes == 0),
  }

  // (2) Role-key conflict & guarantee rules (REQ-7 / #297)
  val inv_role_conflict_and_guarantees =
    accepted_merges.forall(r => role_merge_allowed(r))

  // (3) Privileged vs unprivileged execution & read-only probes (REQ-5)
  val inv_privilege_discipline = and {
    PRIVILEGED_KEYS.forall(k => readonly_probes.get(k)),
    op_history.forall(e => and {
      not(e.password_stored_or_piped),
      (e.op == "plan" or e.op == "check") implies not(e.used_privilege),
      (e.op == "apply" and e.used_privilege) implies e.is_interactive,
    }),
  }

  // (4) Failure classification, zero retries, failed probe != drift, repeated-cause issue opening
  val inv_failure_classification_and_no_retry = and {
    retries_performed == 0,
    last_probe_failed implies (last_check_outcome == "ProbeFailed" and last_exit_code == 1),
    FAILURE_CAUSES.forall(c => (failure_counts.get(c) >= 2) implies opened_issues.contains(c)),
  }

  // (5) Event-first unpushed-work detection & loud credential-less push failure
  val inv_event_first_unpushed_and_loud_push = and {
    (backstop_scan_fired and harness_event_available) implies event_trigger_fired,
    push_attempted_without_creds implies push_failed_loud,
  }

  // (6) #551 completeness hook: all 9 canonical components tracked
  val inv_completeness_551 =
    CANONICAL_COMPONENTS.subseteq(manifest_components)

  val inv_all = and {
    inv_convergence_and_idempotency,
    inv_role_conflict_and_guarantees,
    inv_privilege_discipline,
    inv_failure_classification_and_no_retry,
    inv_event_first_unpushed_and_loud_push,
    inv_completeness_551,
  }
}
