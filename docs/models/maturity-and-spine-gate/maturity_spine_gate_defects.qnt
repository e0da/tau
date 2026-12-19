// Seeded defects for docs/models/maturity-and-spine-gate/maturity_spine_gate.qnt
// One deliberate violation per invariant to prove each invariant is load-bearing.

module maturity_spine_gate_defects {
  import maturity_spine_gate.* from "./maturity_spine_gate"

  // Defect 1: Missing modeled component node (violates inv_completeness)
  action step_defect_missing_component = any {
    step,
    all {
      existing_nodes.contains("gate"),
      existing_nodes' = existing_nodes.exclude(Set("gate")),
      manifest' = manifest,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      prs' = prs,
      next_pr_id' = next_pr_id,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }

  // Defect 2: Overstated maturity level (violates inv_exact_level_soundness)
  action step_defect_overstated_level = any {
    step,
    all {
      computed_level(manifest.get("report")) != "proven",
      reported_level' = reported_level.put("report", "proven"),
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_confidence' = reported_confidence,
      prs' = prs,
      next_pr_id' = next_pr_id,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }

  // Defect 3: Hand-entered confidence diverging from computed evidence (violates inv_confidence_monotonicity)
  action step_defect_hand_entered_confidence = any {
    step,
    all {
      computed_confidence(manifest.get("manifest")) < 100,
      reported_confidence' = reported_confidence.put("manifest", 100),
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      prs' = prs,
      next_pr_id' = next_pr_id,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }

  // Defect 4: Two open draft units for one agent with naive ready block (violates inv_max_one_draft_unit & inv_deadlock_free)
  action step_defect_two_draft_deadlock = any {
    step,
    val d1: Pr = {
      id: next_pr_id,
      agent: "agent_a",
      unit_id: next_pr_id,
      status: "draft",
      is_runtime_code: false,
      is_stateful_subsystem: false,
      has_linked_model: true,
      has_linked_spec: true,
      spec_has_precedent: true,
      level1_exempt_claimed: false,
      has_stateless_reason_and_prop_test: false,
      completeness_passed: true,
      has_deferral_phrase: false,
      has_maintainer_quote: false,
      outbound_deny_match: false,
    }
    val d2: Pr = { ...d1, id: next_pr_id + 1, unit_id: next_pr_id + 1 }
    all {
      open_draft_units(prs, "agent_a").size() == 0,
      prs' = prs.union(Set(d1, d2)),
      next_pr_id' = next_pr_id + 2,
      allow_ready_on_pileup' = false,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
    },
  }

  // Defect 5: Unmodeled runtime-code PR reaches ready (violates inv_gate_b_runtime_spine)
  action step_defect_unmodeled_runtime_ready = any {
    step,
    val bad_pr: Pr = {
      id: next_pr_id,
      agent: "agent_a",
      unit_id: next_pr_id,
      status: "ready",
      is_runtime_code: true,
      is_stateful_subsystem: false,
      has_linked_model: false,
      has_linked_spec: false,
      spec_has_precedent: false,
      level1_exempt_claimed: false,
      has_stateless_reason_and_prop_test: false,
      completeness_passed: false,
      has_deferral_phrase: false,
      has_maintainer_quote: false,
      outbound_deny_match: false,
    }
    all {
      prs' = prs.union(Set(bad_pr)),
      next_pr_id' = next_pr_id + 1,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }

  // Defect 6: Stateful subsystem slips through Level-1 exemption (violates inv_gate_b_no_stateful_exemption)
  action step_defect_stateful_l1_exemption = any {
    step,
    val bad_pr: Pr = {
      id: next_pr_id,
      agent: "agent_b",
      unit_id: next_pr_id,
      status: "ready",
      is_runtime_code: true,
      is_stateful_subsystem: true,
      has_linked_model: false,
      has_linked_spec: false,
      spec_has_precedent: false,
      level1_exempt_claimed: true,
      has_stateless_reason_and_prop_test: true,
      completeness_passed: true,
      has_deferral_phrase: false,
      has_maintainer_quote: false,
      outbound_deny_match: false,
    }
    all {
      prs' = prs.union(Set(bad_pr)),
      next_pr_id' = next_pr_id + 1,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }

  // Defect 7: Unquoted scope-deferring wording slips into PR (violates inv_gate_c_no_unquoted_deferral)
  action step_defect_unquoted_deferral = any {
    step,
    val bad_pr: Pr = {
      id: next_pr_id,
      agent: "agent_a",
      unit_id: next_pr_id,
      status: "draft",
      is_runtime_code: false,
      is_stateful_subsystem: false,
      has_linked_model: true,
      has_linked_spec: true,
      spec_has_precedent: true,
      level1_exempt_claimed: false,
      has_stateless_reason_and_prop_test: false,
      completeness_passed: true,
      has_deferral_phrase: true,
      has_maintainer_quote: false,
      outbound_deny_match: false,
    }
    all {
      gate_a_create_ok(prs, "agent_a", next_pr_id),
      prs' = prs.union(Set(bad_pr)),
      next_pr_id' = next_pr_id + 1,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }

  // Defect 8: Public-repo outbound deny-list leak (violates inv_gate_d_outbound_deny_filter)
  action step_defect_public_outbound_leak = any {
    step,
    val bad_ev: OutboundEvent = {
      id: next_outbound_id,
      kind: "comment",
      target_public: true,
      deny_list_match: true,
    }
    all {
      published_outbound' = published_outbound.union(Set(bad_ev)),
      next_outbound_id' = next_outbound_id + 1,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      prs' = prs,
      next_pr_id' = next_pr_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }

  // Defect 10: Linked spec without ## Precedent section reaches ready (violates inv_gate_b_runtime_spine)
  action step_defect_spec_missing_precedent = any {
    step,
    val bad_pr: Pr = {
      id: next_pr_id,
      agent: "agent_a",
      unit_id: next_pr_id,
      status: "ready",
      is_runtime_code: true,
      is_stateful_subsystem: false,
      has_linked_model: true,
      has_linked_spec: true,
      spec_has_precedent: false,
      level1_exempt_claimed: false,
      has_stateless_reason_and_prop_test: false,
      completeness_passed: true,
      has_deferral_phrase: false,
      has_maintainer_quote: false,
      outbound_deny_match: false,
    }
    all {
      prs' = prs.union(Set(bad_pr)),
      next_pr_id' = next_pr_id + 1,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    },
  }
}
