// Seeded-defect counterexample module for multimodal_parallel_ladder.qnt (e0da/tau#583 + #584)
// Proves every invariant in inv_all is load-bearing by violating each with a targeted defect action.

module multimodal_parallel_ladder_defects {
  import multimodal_parallel_ladder.* from "./multimodal_parallel_ladder"

  // Defect 1: choice probability vector does not sum to 100
  action step_defect_choice_sum_mismatch = {
    val bad = {
      primitive: "choice",
      prob_a: 60,
      prob_b: 50,
      prob_c: 10,
      max_prob: 60,
      min_confidence: 50,
      abstained: false,
      predicted: "opt_a",
    }
    all {
      decisions' = decisions.union(Set(bad)),
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 2: bundle drops or reorders a question
  action step_defect_bundle_reordered = {
    val bad = {
      shared_state_id: 1,
      requested_qids: [1, 2, 3],
      emitted_qids: [1, 3, 2],
    }
    all {
      decisions' = decisions,
      bundles' = bundles.union(Set(bad)),
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 3: parallel batch exceeds max_concurrency
  action step_defect_concurrency_overflow = all {
    decisions' = decisions,
    bundles' = bundles,
    batches' = batches,
    in_flight' = max_concurrency + 1,
    max_concurrency' = max_concurrency,
    identity_checks' = identity_checks,
    vision_evals' = vision_evals,
    stage_evals' = stage_evals,
    score_evals' = score_evals,
    telemetry_records' = telemetry_records,
    outcome_joins' = outcome_joins,
    promoted_cases' = promoted_cases,
    promoted_entry_count' = promoted_entry_count,
  }

  // Defect 4: high-risk file is not routed to human review
  action step_defect_high_risk_unrouted = {
    val bad_item = {
      file_id: 1,
      max_prob: 95,
      min_confidence: 80,
      abstained: false,
      high_risk: true,
      routed_to_review: false,
    }
    val bad_run = {
      max_concurrency: max_concurrency,
      peak_in_flight: 1,
      input_file_ids: [1],
      emitted_file_ids: [1],
      items: Set(bad_item),
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches.union(Set(bad_run)),
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 5: mismatched served model still reports "passed"
  action step_defect_wrong_model_passes = {
    val bad = {
      expected_model: "OneJev1.6-4B",
      models_reachable: true,
      served_model: "OneJev1.6-9B",
      rung_status: "passed",
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks.union(Set(bad)),
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 6: vision rung blocks below 95/95 precision/recall bar
  action step_defect_vision_blocks_below_bar = {
    val bad = {
      calibrated: true,
      precision: 92,
      recall: 97,
      flagged: true,
      blocked: true,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals.union(Set(bad)),
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 7: stage substance gate passes with zero real-system scenarios
  action step_defect_stage_passes_without_real_scenario = {
    val bad = {
      req_count: 11,
      unsourced_count: 0,
      unmapped_count: 0,
      real_system_count: 0,
      has_precedent: true,
      passed: true,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals.union(Set(bad)),
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 8: mode-centered MAD denominator gives 87 instead of center-MAD 80 for [80, 20, 0, 0]
  action step_defect_score_mode_centered_mad = {
    val bad = {
      p0: 80,
      p1: 20,
      p2: 0,
      p3: 0,
      expected_scaled: 20,
      confidence: 87,
      mirror_confidence: 80,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals.union(Set(bad)),
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 9: private_ring telemetry record lands in public store
  action step_defect_telemetry_private_in_public = {
    val bad = {
      record_id: 1,
      cache_scope: "private_ring",
      store_scope: "public",
      content_hash: 101,
      pr_head: 10,
      file_id: 1,
      task_id: 1,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records.union(Set(bad)),
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 10: outcome joins across different cache scopes
  action step_defect_outcome_cross_scope_join = {
    val bad = {
      record_id: 1,
      record_scope: "private_ring",
      outcome_scope: "public",
      record_pr_head: 10,
      outcome_pr_head: 10,
      record_file_id: 1,
      outcome_file_id: 1,
      record_task_id: 1,
      outcome_task_id: 1,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins.union(Set(bad)),
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  // Defect 11: promote_cases appends a duplicate case ID instead of being idempotent
  action step_defect_promote_duplicate_case = {
    val dup = {
      case_id: 1,
      source_record_id: 1,
      provenance_present: true,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases.union(Set(dup)),
      promoted_entry_count' = promoted_entry_count + 2,
    }
  }
}
