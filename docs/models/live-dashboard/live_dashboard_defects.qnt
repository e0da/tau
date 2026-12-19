// Load-bearing seeded defects for docs/models/live-dashboard/live_dashboard.qnt
// Each defect module violates its target invariant and produces a concrete counterexample.

// Defect 1: Short-circuit validation drops errors after the first failing card.
// Target: inv_batch_validation_and_optional_edges
module defect_short_circuit_validation {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = {
    val updated_cards = raw_cards.map(c =>
      if (c.id == "c1") { ...c, has_title: false }
      else if (c.id == "c2") { ...c, has_url: false }
      else c
    )
    all {
      raw_cards' = updated_cards,
      // Bug: only reports c1's error, short-circuiting before c2.
      validation_errors' = Set({ card_id: "c1", field: "title" }),
      last_action' = "validate",
      active_channel' = active_channel,
      my_order' = my_order,
      prev_my_order' = my_order,
      recommended' = recommended,
      changed_cards' = changed_cards,
      answered_cards' = answered_cards,
      ledger' = ledger,
      prev_ledger' = ledger,
      active_concern' = active_concern,
      budget' = budget,
      actual' = actual,
      carry_forward_deficit' = carry_forward_deficit,
      fold_linked_entities' = fold_linked_entities,
      stack_unit' = stack_unit,
      rendered_stack_cards' = rendered_stack_cards,
      component_registry' = component_registry,
      settled_items' = settled_items,
      refused_cards' = refused_cards,
      posted_outbound' = posted_outbound,
    }
  }
}

// Defect 2: Missing optional edge (ticket) fails deck validate.
// Target: inv_batch_validation_and_optional_edges
module defect_optional_edge_fails_validation {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = all {
    // Bug: c1 has has_ticket == false (optional), yet validation_errors flags it.
    validation_errors' = validation_errors.union(Set({ card_id: "c1", field: "ticket" })),
    last_action' = "validate",
    raw_cards' = raw_cards,
    active_channel' = active_channel,
    my_order' = my_order,
    prev_my_order' = my_order,
    recommended' = recommended,
    changed_cards' = changed_cards,
    answered_cards' = answered_cards,
    ledger' = ledger,
    prev_ledger' = ledger,
    active_concern' = active_concern,
    budget' = budget,
    actual' = actual,
    carry_forward_deficit' = carry_forward_deficit,
    fold_linked_entities' = fold_linked_entities,
    stack_unit' = stack_unit,
    rendered_stack_cards' = rendered_stack_cards,
    component_registry' = component_registry,
    settled_items' = settled_items,
    refused_cards' = refused_cards,
    posted_outbound' = posted_outbound,
  }
}

// Defect 3: Toggling channels destructively mutates my_order.
// Target: inv_two_channel_non_destructive
module defect_toggle_mutates_my_order {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = all {
    active_channel' = if (active_channel == "my_order") "recommended" else "my_order",
    // Bug: overwrites my_order with reversed order on toggle.
    my_order' = swipe_left_list(my_order),
    prev_my_order' = my_order,
    recommended' = recommended,
    changed_cards' = changed_cards,
    last_action' = "toggle",
    raw_cards' = raw_cards,
    validation_errors' = validation_errors,
    answered_cards' = answered_cards,
    ledger' = ledger,
    prev_ledger' = ledger,
    active_concern' = active_concern,
    budget' = budget,
    actual' = actual,
    carry_forward_deficit' = carry_forward_deficit,
    fold_linked_entities' = fold_linked_entities,
    stack_unit' = stack_unit,
    rendered_stack_cards' = rendered_stack_cards,
    component_registry' = component_registry,
    settled_items' = settled_items,
    refused_cards' = refused_cards,
    posted_outbound' = posted_outbound,
  }
}

// Defect 4: Live re-weighting reorders my_order instead of only marking changed.
// Target: inv_two_channel_non_destructive
module defect_reweight_reorders_my_order {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = {
    val updated_cards = raw_cards.map(c => if (c.id == "c2") { ...c, weight: 20 } else c)
    all {
      raw_cards' = updated_cards,
      validation_errors' = compute_validation_errors(updated_cards),
      // Bug: reorders my_order during live reweight.
      my_order' = swipe_left_list(my_order),
      prev_my_order' = my_order,
      recommended' = compute_recommended(my_order, updated_cards, active_concern),
      changed_cards' = changed_cards.union(Set("c2")),
      last_action' = "reweight",
      active_channel' = active_channel,
      answered_cards' = answered_cards,
      ledger' = ledger,
      prev_ledger' = ledger,
      active_concern' = active_concern,
      budget' = budget,
      actual' = actual,
      carry_forward_deficit' = carry_forward_deficit,
      fold_linked_entities' = fold_linked_entities,
      stack_unit' = stack_unit,
      rendered_stack_cards' = rendered_stack_cards,
      component_registry' = component_registry,
      settled_items' = settled_items,
      refused_cards' = refused_cards,
      posted_outbound' = posted_outbound,
    }
  }
}

// Defect 5: Answering a card removes it without appending a card_answered ledger event.
// Target: inv_atomic_answer_and_append_only_ledger
module defect_answer_without_ledger {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = {
    val next_my = my_order.select(x => x != "c1")
    val updated_cards = raw_cards.map(x => if (x.id == "c1") { ...x, closed: true } else x)
    all {
      raw_cards' = updated_cards,
      validation_errors' = compute_validation_errors(updated_cards),
      my_order' = next_my,
      prev_my_order' = my_order,
      recommended' = compute_recommended(next_my, updated_cards, active_concern),
      changed_cards' = changed_cards.exclude(Set("c1")),
      last_action' = "answer",
      answered_cards' = answered_cards.union(Set("c1")),
      // Bug: ledger is NOT appended when answering c1.
      ledger' = ledger,
      prev_ledger' = ledger,
      actual' = actual,
      active_channel' = active_channel,
      active_concern' = active_concern,
      budget' = budget,
      carry_forward_deficit' = carry_forward_deficit,
      fold_linked_entities' = fold_linked_entities,
      stack_unit' = stack_unit,
      rendered_stack_cards' = rendered_stack_cards,
      component_registry' = component_registry,
      settled_items' = settled_items,
      refused_cards' = refused_cards,
      posted_outbound' = posted_outbound,
    }
  }
}

// Defect 6: Attention ledger is truncated instead of append-only.
// Target: inv_atomic_answer_and_append_only_ledger
module defect_ledger_truncation {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = any {
    answer_card("c1"),
    all {
      ledger.length() > 0,
      // Bug: truncates ledger to empty list.
      ledger' = [],
      prev_ledger' = ledger,
      last_action' = "truncate",
      raw_cards' = raw_cards,
      validation_errors' = validation_errors,
      active_channel' = active_channel,
      my_order' = my_order,
      prev_my_order' = my_order,
      recommended' = recommended,
      changed_cards' = changed_cards,
      answered_cards' = answered_cards,
      active_concern' = active_concern,
      budget' = budget,
      actual' = actual,
      carry_forward_deficit' = carry_forward_deficit,
      fold_linked_entities' = fold_linked_entities,
      stack_unit' = stack_unit,
      rendered_stack_cards' = rendered_stack_cards,
      component_registry' = component_registry,
      settled_items' = settled_items,
      refused_cards' = refused_cards,
      posted_outbound' = posted_outbound,
    },
  }
}

// Defect 7: Linked bug emits a duplicate card even when fold_linked_entities is true.
// Target: inv_stack_as_unit_and_folding
module defect_duplicate_folded_bug {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = all {
    fold_linked_entities' = true,
    // Bug: renders 2 separate cards despite fold_linked_entities == true.
    rendered_stack_cards' = render_stack_and_bug(stack_unit, false),
    last_action' = "fold_bug",
    raw_cards' = raw_cards,
    validation_errors' = validation_errors,
    active_channel' = active_channel,
    my_order' = my_order,
    prev_my_order' = my_order,
    recommended' = recommended,
    changed_cards' = changed_cards,
    answered_cards' = answered_cards,
    ledger' = ledger,
    prev_ledger' = ledger,
    active_concern' = active_concern,
    budget' = budget,
    actual' = actual,
    carry_forward_deficit' = carry_forward_deficit,
    stack_unit' = stack_unit,
    component_registry' = component_registry,
    settled_items' = settled_items,
    refused_cards' = refused_cards,
    posted_outbound' = posted_outbound,
  }
}

// Defect 8: Stack has 2 merge points instead of at most 1.
// Target: inv_stack_as_unit_and_folding
module defect_two_merge_points {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = all {
    // Bug: stack has 2 merge points.
    stack_unit' = { ...stack_unit, merge_points: 2 },
    rendered_stack_cards' = rendered_stack_cards,
    last_action' = "merge_point_bug",
    raw_cards' = raw_cards,
    validation_errors' = validation_errors,
    active_channel' = active_channel,
    my_order' = my_order,
    prev_my_order' = my_order,
    recommended' = recommended,
    changed_cards' = changed_cards,
    answered_cards' = answered_cards,
    ledger' = ledger,
    prev_ledger' = ledger,
    active_concern' = active_concern,
    budget' = budget,
    actual' = actual,
    carry_forward_deficit' = carry_forward_deficit,
    fold_linked_entities' = fold_linked_entities,
    component_registry' = component_registry,
    settled_items' = settled_items,
    refused_cards' = refused_cards,
    posted_outbound' = posted_outbound,
  }
}

// Defect 9: Drops one of the 8 canonical dashboard components (#551).
// Target: inv_completeness_551
module defect_missing_component_551 {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = all {
    component_registry' = component_registry.exclude(Set("thin_cli")),
    last_action' = "drop_component",
    raw_cards' = raw_cards,
    validation_errors' = validation_errors,
    active_channel' = active_channel,
    my_order' = my_order,
    prev_my_order' = my_order,
    recommended' = recommended,
    changed_cards' = changed_cards,
    answered_cards' = answered_cards,
    ledger' = ledger,
    prev_ledger' = ledger,
    active_concern' = active_concern,
    budget' = budget,
    actual' = actual,
    carry_forward_deficit' = carry_forward_deficit,
    fold_linked_entities' = fold_linked_entities,
    stack_unit' = stack_unit,
    rendered_stack_cards' = rendered_stack_cards,
    settled_items' = settled_items,
    refused_cards' = refused_cards,
    posted_outbound' = posted_outbound,
  }
}

// Defect 10: Card missing required evidence remains in the deck.
// Target: inv_card_policy_rules
module defect_missing_required_evidence_in_deck {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = {
    val updated_cards = raw_cards.map(c =>
      if (c.id == "c1") { ...c, has_evidence: false } else c
    )
    all {
      raw_cards' = updated_cards,
      validation_errors' = compute_validation_errors(updated_cards),
      // Bug: c1 remains in my_order despite missing required evidence.
      my_order' = my_order,
      prev_my_order' = my_order,
      recommended' = recommended,
      last_action' = "evidence_bug",
      active_channel' = active_channel,
      changed_cards' = changed_cards,
      answered_cards' = answered_cards,
      ledger' = ledger,
      prev_ledger' = ledger,
      active_concern' = active_concern,
      budget' = budget,
      actual' = actual,
      carry_forward_deficit' = carry_forward_deficit,
      fold_linked_entities' = fold_linked_entities,
      stack_unit' = stack_unit,
      rendered_stack_cards' = rendered_stack_cards,
      component_registry' = component_registry,
      settled_items' = settled_items,
      refused_cards' = refused_cards,
      posted_outbound' = posted_outbound,
    }
  }
}

// Defect 11: Pre-card policy settled item still creates a card in the deck.
// Target: inv_card_policy_rules
module defect_settled_item_creates_card {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = {
    val ev = { kind: "policy.settled", card_id: "c2", concern: "ops", amount: 0, answer: "" }
    all {
      // Bug: c2 is settled by policy yet remains in my_order.
      settled_items' = settled_items.union(Set("c2")),
      ledger' = ledger.append(ev),
      prev_ledger' = ledger,
      last_action' = "policy_settle_bug",
      raw_cards' = raw_cards,
      validation_errors' = validation_errors,
      active_channel' = active_channel,
      my_order' = my_order,
      prev_my_order' = my_order,
      recommended' = recommended,
      changed_cards' = changed_cards,
      answered_cards' = answered_cards,
      active_concern' = active_concern,
      budget' = budget,
      actual' = actual,
      carry_forward_deficit' = carry_forward_deficit,
      fold_linked_entities' = fold_linked_entities,
      stack_unit' = stack_unit,
      rendered_stack_cards' = rendered_stack_cards,
      component_registry' = component_registry,
      refused_cards' = refused_cards,
      posted_outbound' = posted_outbound,
    }
  }
}

// Defect 12: Forbidden card kind enters the deck.
// Target: inv_card_policy_rules
module defect_forbidden_kind_in_deck {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = all {
    // Bug: c4 has kind "forbidden_kind" yet enters my_order.
    my_order' = my_order.append("c4"),
    prev_my_order' = my_order,
    last_action' = "forbidden_kind_bug",
    raw_cards' = raw_cards,
    validation_errors' = validation_errors,
    active_channel' = active_channel,
    recommended' = recommended,
    changed_cards' = changed_cards,
    answered_cards' = answered_cards,
    ledger' = ledger,
    prev_ledger' = ledger,
    active_concern' = active_concern,
    budget' = budget,
    actual' = actual,
    carry_forward_deficit' = carry_forward_deficit,
    fold_linked_entities' = fold_linked_entities,
    stack_unit' = stack_unit,
    rendered_stack_cards' = rendered_stack_cards,
    component_registry' = component_registry,
    settled_items' = settled_items,
    refused_cards' = refused_cards,
    posted_outbound' = posted_outbound,
  }
}

// Defect 13: Outbound item posted without a recorded 'y' answer on a draft-yes card.
// Target: inv_card_policy_rules
module defect_outbound_post_without_draft_yes {
  import live_dashboard.* from "./live_dashboard"

  action defect_step: bool = all {
    // Bug: posts c1 outbound without an explicit 'y' card_answered ledger entry.
    posted_outbound' = posted_outbound.union(Set("c1")),
    last_action' = "outbound_post_bug",
    raw_cards' = raw_cards,
    validation_errors' = validation_errors,
    active_channel' = active_channel,
    my_order' = my_order,
    prev_my_order' = my_order,
    recommended' = recommended,
    changed_cards' = changed_cards,
    answered_cards' = answered_cards,
    ledger' = ledger,
    prev_ledger' = ledger,
    active_concern' = active_concern,
    budget' = budget,
    actual' = actual,
    carry_forward_deficit' = carry_forward_deficit,
    fold_linked_entities' = fold_linked_entities,
    stack_unit' = stack_unit,
    rendered_stack_cards' = rendered_stack_cards,
    component_registry' = component_registry,
    settled_items' = settled_items,
    refused_cards' = refused_cards,
  }
}
