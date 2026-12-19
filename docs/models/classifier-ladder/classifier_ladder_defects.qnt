// Seeded defects for docs/models/classifier-ladder/classifier_ladder.qnt
// Proves every invariant is load-bearing by producing a concrete counterexample.

module classifier_ladder_defects {
  import classifier_ladder.* from "./classifier_ladder"

  // Defect 1: Low-confidence prediction fails to abstain (violates inv_abstention_and_fallback_soundness)
  action step_defect_abstain_mismatch = any {
    step,
    val bad: ClassificationDecision = {
      confidence: 60,
      min_confidence: 90,
      abstained: false,
      predicted: "pass",
      route_threshold: 85,
      fallback_delegated: true,
    }
    all {
      decisions' = decisions.union(Set(bad)),
      rung_evals' = rung_evals,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 2: Fallback delegates even when confidence >= route_threshold (violates inv_abstention_and_fallback_soundness)
  action step_defect_fallback_wrong_route = any {
    step,
    val bad: ClassificationDecision = {
      confidence: 95,
      min_confidence: 75,
      abstained: false,
      predicted: "pass",
      route_threshold: 85,
      fallback_delegated: true,
    }
    all {
      decisions' = decisions.union(Set(bad)),
      rung_evals' = rung_evals,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 3: Below-bar classifier rung blocks (violates inv_calibration_gated_blocking)
  action step_defect_below_bar_blocks = any {
    step,
    val bad: RungEval = {
      rung_kind: "classifier",
      precision: 90,
      recall: 96,
      precision_bar: 95,
      recall_bar: 95,
      calibrated: true,
      abstained: false,
      blocked: true,
      advisory_warning: false,
      escalated_cold_review: false,
      status: "failed",
    }
    all {
      rung_evals' = rung_evals.union(Set(bad)),
      decisions' = decisions,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 4: Calibrated rung abstention blocks instead of advisory + cold review (violates inv_calibration_gated_blocking)
  action step_defect_abstention_blocks = any {
    step,
    val bad: RungEval = {
      rung_kind: "classifier",
      precision: 96,
      recall: 96,
      precision_bar: 95,
      recall_bar: 95,
      calibrated: true,
      abstained: true,
      blocked: true,
      advisory_warning: false,
      escalated_cold_review: false,
      status: "failed",
    }
    all {
      rung_evals' = rung_evals.union(Set(bad)),
      decisions' = decisions,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 5: Classifier invoked before deterministic rung runs (violates inv_deterministic_first_ordering)
  action step_defect_classifier_before_det = any {
    step,
    all {
      not(det_ran),
      classifier_invoked_this_run' = true,
      decisions' = decisions,
      rung_evals' = rung_evals,
      det_ran' = det_ran,
      det_failed' = det_failed,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 6: Cache hit crosses cache_scope boundary (violates inv_content_hash_cache_soundness)
  action step_defect_cache_cross_scope = any {
    step,
    val bad: CacheLookup = {
      key: { content_hash: "c_1", rule_hash: "r_1", cache_scope: "public" },
      was_in_cache: true,
      cache_hit: true,
      invoked_classifier: false,
      returned_scope: "private_ring",
    }
    all {
      cache_lookups' = cache_lookups.union(Set(bad)),
      decisions' = decisions,
      rung_evals' = rung_evals,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 7: Cache hit still re-invokes classifier (violates inv_content_hash_cache_soundness)
  action step_defect_cache_hit_reinvokes = any {
    step,
    val bad: CacheLookup = {
      key: { content_hash: "c_1", rule_hash: "r_1", cache_scope: "public" },
      was_in_cache: true,
      cache_hit: true,
      invoked_classifier: true,
      returned_scope: "public",
    }
    all {
      cache_lookups' = cache_lookups.union(Set(bad)),
      decisions' = decisions,
      rung_evals' = rung_evals,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 8: Stale green SHA satisfies tau pr ready on new head (violates inv_pre_review_head_sha_and_no_false_pass)
  action step_defect_stale_sha_pr_ready = any {
    step,
    all {
      current_head_sha' = "sha_2",
      last_green_sha' = "sha_1",
      ladder_green' = true,
      pr_ready_granted' = true,
      pr_ready_sha' = "sha_1",
      det_ran' = true,
      det_failed' = false,
      required_rung_unavailable' = false,
      decisions' = decisions,
      rung_evals' = rung_evals,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      manifest_components' = manifest_components,
    },
  }

  // Defect 9: Unavailable required rung still reports ladder_green (violates inv_pre_review_head_sha_and_no_false_pass)
  action step_defect_unavailable_false_pass = any {
    step,
    all {
      det_ran' = true,
      det_failed' = false,
      required_rung_unavailable' = true,
      ladder_green' = true,
      last_green_sha' = current_head_sha,
      pr_ready_granted' = true,
      pr_ready_sha' = current_head_sha,
      decisions' = decisions,
      rung_evals' = rung_evals,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      manifest_components' = manifest_components,
    },
  }

  // Defect 10: Canonical component dropped from manifest (violates inv_completeness_551)
  action step_defect_missing_canonical_component = any {
    step,
    all {
      manifest_components' = CANONICAL_COMPONENTS.exclude(Set("onejev_adapter")),
      decisions' = decisions,
      rung_evals' = rung_evals,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
    },
  }
}
