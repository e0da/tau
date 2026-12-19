// Level 2 Quint formal model for Live Dashboard (e0da/tau#543)
//
// Proves inv_all combining:
//   1. inv_batch_validation_and_optional_edges
//   2. inv_two_channel_non_destructive
//   3. inv_atomic_answer_and_append_only_ledger
//   4. inv_stack_as_unit_and_folding
//   5. inv_completeness_551
//   6. inv_card_policy_rules

module live_dashboard {
  type CardId = str
  type Concern = str
  type Channel = str
  type ReviewKind = str

  type RawCard = {
    id: CardId,
    kind: str,
    requires_evidence: bool,
    has_evidence: bool,
    has_title: bool,
    has_url: bool,
    has_ticket: bool,
    has_pr: bool,
    has_owner: bool,
    concern: Concern,
    weight: int,
    closed: bool,
    is_draft: bool,
    review_kind: ReviewKind,
  }

  type ValidationError = {
    card_id: CardId,
    field: str,
  }

  type LedgerEvent = {
    kind: str,
    card_id: CardId,
    concern: Concern,
    amount: int,
    answer: str,
  }

  type StackUnit = {
    stack_id: CardId,
    pr_count: int,
    merge_points: int,
    weight: int,
    all_draft: bool,
    has_owner: bool,
    linked_bug_id: CardId,
    linked_bug_weight: int,
  }

  type RenderedCard = {
    id: CardId,
    weight: int,
    carries_stack: bool,
    carries_bug: bool,
  }

  pure val CANONICAL_COMPONENTS: Set[str] = Set(
    "dashboard_schemas",
    "resolver_graph",
    "deck_validator",
    "generic_resolvers",
    "deck_channels",
    "attention_budget",
    "liveview_ui",
    "thin_cli",
  )

  pure val CONCERNS: Set[Concern] = Set("review", "build", "ops")
  pure val FORBIDDEN_KINDS: Set[str] = Set("forbidden_kind")

  pure def max_int(a: int, b: int): int = if (a >= b) a else b

  // Batch validation: collects ALL missing required fields across ALL cards in one pass.
  // Optional edges (has_ticket, has_pr, has_owner) never produce validation errors.
  pure def compute_validation_errors(cards: Set[RawCard]): Set[ValidationError] =
    cards.fold(Set(), (acc, c) => {
      val e1 = if (not(c.has_title)) Set({ card_id: c.id, field: "title" }) else Set()
      val e2 = if (not(c.has_url)) Set({ card_id: c.id, field: "url" }) else Set()
      val e3 = if (c.requires_evidence and not(c.has_evidence)) Set({ card_id: c.id, field: "evidence" }) else Set()
      acc.union(e1).union(e2).union(e3)
    })

  // Effective weight for recommended ordering: active slot concern gets a priority boost,
  // then within concern cards are ordered by card weight.
  pure def effective_score(c: RawCard, active_concern: Concern): int =
    if (c.concern == active_concern) 100 + c.weight else c.weight

  // Sort two open cards for recommended channel (deterministic total order on 3-card domain).
  pure def card_by_id(cards: Set[RawCard], cid: CardId): RawCard =
    cards.fold(
      {
        id: cid, kind: "review", requires_evidence: false, has_evidence: true,
        has_title: true, has_url: true, has_ticket: false, has_pr: false,
        has_owner: false, concern: "review", weight: 0, closed: true, is_draft: false,
        review_kind: "direct",
      },
      (acc, c) => if (c.id == cid) c else acc
    )

  pure def is_eligible_for_deck(c: RawCard): bool =
    not(c.closed)
    and not(c.is_draft)
    and not(FORBIDDEN_KINDS.contains(c.kind))
    and (not(c.requires_evidence) or c.has_evidence)

  // Compute recommended order over open, non-draft cards: active concern first, then weight desc.
  pure def compute_recommended(
    order: List[CardId],
    cards: Set[RawCard],
    active_concern: Concern,
  ): List[CardId] = {
    val eligible = order.select(cid => is_eligible_for_deck(card_by_id(cards, cid)))
    // Insertion sort over small bounded list (<= 3 elements) for Apalache compatibility.
    eligible.foldl([], (sorted, cid) => {
      val score = effective_score(card_by_id(cards, cid), active_concern)
      val before = sorted.select(x => effective_score(card_by_id(cards, x), active_concern) >= score)
      val after = sorted.select(x => effective_score(card_by_id(cards, x), active_concern) < score)
      before.concat([cid]).concat(after)
    })
  }

  // Move card at index 0 back by 1 step in my_order (swipe-left).
  pure def swipe_left_list(xs: List[CardId]): List[CardId] =
    if (xs.length() <= 1) xs
    else if (xs.length() == 2) [xs[1], xs[0]]
    else [xs[1], xs[0], xs[2]]

  // Render stack + optional linked bug according to fold_linked_entities.
  pure def render_stack_and_bug(s: StackUnit, fold_enabled: bool): Set[RenderedCard] =
    if (s.linked_bug_id == "") {
      Set({ id: s.stack_id, weight: s.weight, carries_stack: true, carries_bug: false })
    } else if (fold_enabled) {
      Set({
        id: s.stack_id,
        weight: max_int(s.weight, s.linked_bug_weight),
        carries_stack: true,
        carries_bug: true,
      })
    } else {
      Set(
        { id: s.stack_id, weight: s.weight, carries_stack: true, carries_bug: false },
        { id: s.linked_bug_id, weight: s.linked_bug_weight, carries_stack: false, carries_bug: true },
      )
    }

  // State variables
  var raw_cards: Set[RawCard]
  var validation_errors: Set[ValidationError]
  var active_channel: Channel
  var my_order: List[CardId]
  var prev_my_order: List[CardId]
  var recommended: List[CardId]
  var changed_cards: Set[CardId]
  var last_action: str
  var answered_cards: Set[CardId]
  var ledger: List[LedgerEvent]
  var prev_ledger: List[LedgerEvent]
  var active_concern: Concern
  var budget: Concern -> int
  var actual: Concern -> int
  var carry_forward_deficit: Concern -> int
  var fold_linked_entities: bool
  var stack_unit: StackUnit
  var rendered_stack_cards: Set[RenderedCard]
  var component_registry: Set[str]
  var settled_items: Set[CardId]
  var refused_cards: Set[CardId]
  var posted_outbound: Set[CardId]

  pure val INITIAL_CARDS: Set[RawCard] = Set(
    {
      id: "c1", kind: "draft-yes", requires_evidence: true, has_evidence: true,
      has_title: true, has_url: true, has_ticket: false, has_pr: true,
      has_owner: false, concern: "review", weight: 5, closed: false, is_draft: false,
      review_kind: "direct",
    },
    {
      id: "c2", kind: "build", requires_evidence: false, has_evidence: true,
      has_title: true, has_url: true, has_ticket: true, has_pr: false,
      has_owner: false, concern: "build", weight: 8, closed: false, is_draft: false,
      review_kind: "team",
    },
    {
      id: "c3", kind: "ops", requires_evidence: false, has_evidence: true,
      has_title: true, has_url: true, has_ticket: false, has_pr: true,
      has_owner: true, concern: "ops", weight: 3, closed: false, is_draft: true,
      review_kind: "direct",
    },
    {
      id: "c4", kind: "forbidden_kind", requires_evidence: false, has_evidence: true,
      has_title: true, has_url: true, has_ticket: false, has_pr: false,
      has_owner: false, concern: "ops", weight: 1, closed: false, is_draft: false,
      review_kind: "direct",
    },
  )

  pure val INITIAL_STACK: StackUnit = {
    stack_id: "stack-1",
    pr_count: 3,
    merge_points: 1,
    weight: 6,
    all_draft: false,
    has_owner: false,
    linked_bug_id: "bug-1",
    linked_bug_weight: 9,
  }

  action init: bool = all {
    raw_cards' = INITIAL_CARDS,
    validation_errors' = compute_validation_errors(INITIAL_CARDS),
    active_channel' = "my_order",
    my_order' = ["c1", "c2"],
    prev_my_order' = ["c1", "c2"],
    recommended' = compute_recommended(["c1", "c2"], INITIAL_CARDS, "review"),
    changed_cards' = Set(),
    last_action' = "init",
    answered_cards' = Set(),
    ledger' = [],
    prev_ledger' = [],
    active_concern' = "review",
    budget' = Map("review" -> 4, "build" -> 4, "ops" -> 2),
    actual' = Map("review" -> 0, "build" -> 0, "ops" -> 0),
    carry_forward_deficit' = Map("review" -> 0, "build" -> 0, "ops" -> 0),
    fold_linked_entities' = true,
    stack_unit' = INITIAL_STACK,
    rendered_stack_cards' = render_stack_and_bug(INITIAL_STACK, true),
    component_registry' = CANONICAL_COMPONENTS,
    settled_items' = Set(),
    refused_cards' = Set(),
    posted_outbound' = Set(),
  }

  // Action 1: Toggle between my_order and recommended (strictly non-destructive).
  action toggle_channel: bool = all {
    active_channel' = if (active_channel == "my_order") "recommended" else "my_order",
    my_order' = my_order,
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

  // Action 2: Live re-weighting of a card — reorders recommended immediately,
  // never reorders my_order, only marks the card in changed_cards.
  action reweight_card(cid: CardId, new_weight: int): bool = {
    val updated_cards = raw_cards.map(c => if (c.id == cid) { ...c, weight: new_weight } else c)
    all {
      my_order.select(x => x == cid).length() > 0,
      raw_cards' = updated_cards,
      validation_errors' = compute_validation_errors(updated_cards),
      my_order' = my_order,
      prev_my_order' = my_order,
      recommended' = compute_recommended(my_order, updated_cards, active_concern),
      changed_cards' = changed_cards.union(Set(cid)),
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

  // Action 3: Swipe-left moves top card back by 1 step in my_order.
  action swipe_left: bool = all {
    my_order.length() >= 2,
    my_order' = swipe_left_list(my_order),
    prev_my_order' = my_order,
    recommended' = recommended,
    changed_cards' = changed_cards,
    last_action' = "swipe_left",
    active_channel' = active_channel,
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

  // Action 4: Answer a card (swipe-right / button / answer key) —
  // atomically removes card from both channels AND appends card_answered event tagged by concern.
  action answer_card(cid: CardId): bool = {
    val c = card_by_id(raw_cards, cid)
    val next_my = my_order.select(x => x != cid)
    val updated_cards = raw_cards.map(x => if (x.id == cid) { ...x, closed: true } else x)
    val ev = {
      kind: "card_answered",
      card_id: cid,
      concern: c.concern,
      amount: 1,
      answer: if (c.kind == "draft-yes") "y" else "ack",
    }
    all {
      my_order.select(x => x == cid).length() > 0,
      not(answered_cards.contains(cid)),
      raw_cards' = updated_cards,
      validation_errors' = compute_validation_errors(updated_cards),
      my_order' = next_my,
      prev_my_order' = my_order,
      recommended' = compute_recommended(next_my, updated_cards, active_concern),
      changed_cards' = changed_cards.exclude(Set(cid)),
      last_action' = "answer",
      answered_cards' = answered_cards.union(Set(cid)),
      ledger' = ledger.append(ev),
      prev_ledger' = ledger,
      actual' = actual.set(c.concern, actual.get(c.concern) + 1),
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

  // Action 5: Close a subject externally — leaves both channels cleanly.
  action close_subject(cid: CardId): bool = {
    val next_my = my_order.select(x => x != cid)
    val updated_cards = raw_cards.map(x => if (x.id == cid) { ...x, closed: true } else x)
    all {
      my_order.select(x => x == cid).length() > 0,
      raw_cards' = updated_cards,
      validation_errors' = compute_validation_errors(updated_cards),
      my_order' = next_my,
      prev_my_order' = my_order,
      recommended' = compute_recommended(next_my, updated_cards, active_concern),
      changed_cards' = changed_cards.exclude(Set(cid)),
      last_action' = "close",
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

  // Action 6: Interrupt borrow — debits a named concern and logs interrupt_borrow.
  action interrupt_borrow(concern: Concern): bool = {
    val ev = { kind: "interrupt_borrow", card_id: "", concern: concern, amount: 1, answer: "" }
    all {
      CONCERNS.contains(concern),
      budget.get(concern) > 0,
      budget' = budget.set(concern, budget.get(concern) - 1),
      ledger' = ledger.append(ev),
      prev_ledger' = ledger,
      last_action' = "borrow",
      raw_cards' = raw_cards,
      validation_errors' = validation_errors,
      active_channel' = active_channel,
      my_order' = my_order,
      prev_my_order' = my_order,
      recommended' = recommended,
      changed_cards' = changed_cards,
      answered_cards' = answered_cards,
      active_concern' = active_concern,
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

  // Action 7: Period reconcile — carries forward deficit and explicitly logs repay or forgive.
  action period_reconcile(concern: Concern, forgive: bool): bool = {
    val raw_deficit = budget.get(concern) - actual.get(concern)
    val deficit = if (raw_deficit > 0) raw_deficit else 0
    val ev_kind = if (forgive) "reconcile_forgive" else "reconcile_repay"
    val next_carry = if (forgive) 0 else carry_forward_deficit.get(concern) + deficit
    val ev = { kind: ev_kind, card_id: "", concern: concern, amount: deficit, answer: "" }
    all {
      CONCERNS.contains(concern),
      carry_forward_deficit' = carry_forward_deficit.set(concern, next_carry),
      ledger' = ledger.append(ev),
      prev_ledger' = ledger,
      last_action' = "reconcile",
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
      fold_linked_entities' = fold_linked_entities,
      stack_unit' = stack_unit,
      rendered_stack_cards' = rendered_stack_cards,
      component_registry' = component_registry,
      settled_items' = settled_items,
      refused_cards' = refused_cards,
      posted_outbound' = posted_outbound,
    }
  }

  // Action 8: Toggle fold_linked_entities view setting.
  action toggle_folding: bool = {
    val next_fold = not(fold_linked_entities)
    all {
      fold_linked_entities' = next_fold,
      rendered_stack_cards' = render_stack_and_bug(stack_unit, next_fold),
      last_action' = "toggle_fold",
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

  // Action 9: Mutate card required fields (to exercise batch validation).
  action corrupt_required_fields: bool = {
    val updated_cards = raw_cards.map(c =>
      if (c.id == "c1") { ...c, has_title: false }
      else if (c.id == "c2") { ...c, has_url: false }
      else c
    )
    all {
      raw_cards' = updated_cards,
      validation_errors' = compute_validation_errors(updated_cards),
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

  // Action 10: Pre-card policy settlement — logs policy.settled and never creates a deck card.
  action settle_by_policy(item_id: CardId): bool = {
    val ev = { kind: "policy.settled", card_id: item_id, concern: "ops", amount: 0, answer: "" }
    all {
      not(settled_items.contains(item_id)),
      my_order.select(x => x == item_id).length() == 0,
      recommended.select(x => x == item_id).length() == 0,
      settled_items' = settled_items.union(Set(item_id)),
      ledger' = ledger.append(ev),
      prev_ledger' = ledger,
      last_action' = "policy_settle",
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

  // Action 11: Refuse forbidden card kind — logs card.refused and never admits it to the deck.
  action refuse_forbidden_card(cid: CardId): bool = {
    val c = card_by_id(raw_cards, cid)
    val ev = { kind: "card.refused", card_id: cid, concern: c.concern, amount: 0, answer: "" }
    all {
      FORBIDDEN_KINDS.contains(c.kind),
      not(refused_cards.contains(cid)),
      refused_cards' = refused_cards.union(Set(cid)),
      ledger' = ledger.append(ev),
      prev_ledger' = ledger,
      last_action' = "refuse_forbidden",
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
      posted_outbound' = posted_outbound,
    }
  }

  // Action 12: Post outbound item — requires a draft-yes card with explicit 'y' answer in ledger.
  action post_outbound(cid: CardId): bool = {
    val c = card_by_id(raw_cards, cid)
    all {
      c.kind == "draft-yes",
      not(posted_outbound.contains(cid)),
      ledger.indices().exists(i =>
        ledger[i].kind == "card_answered"
        and ledger[i].card_id == cid
        and ledger[i].answer == "y"
      ),
      posted_outbound' = posted_outbound.union(Set(cid)),
      last_action' = "post_outbound",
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

  action step: bool = any {
    toggle_channel,
    nondet cid = Set("c1", "c2").oneOf()
    nondet w = Set(2, 10).oneOf()
    reweight_card(cid, w),
    swipe_left,
    nondet cid = Set("c1", "c2").oneOf()
    answer_card(cid),
    nondet cid = Set("c1", "c2").oneOf()
    close_subject(cid),
    nondet c = CONCERNS.oneOf()
    interrupt_borrow(c),
    nondet c = CONCERNS.oneOf()
    nondet f = Set(true, false).oneOf()
    period_reconcile(c, f),
    toggle_folding,
    corrupt_required_fields,
    settle_by_policy("item-settled"),
    refuse_forbidden_card("c4"),
    post_outbound("c1"),
  }

  // -------------------------------------------------------------------------
  // Invariants
  // -------------------------------------------------------------------------

  // 1. Batch validation reports ALL missing required edges in one pass;
  //    optional missing edges never fail validation.
  val inv_batch_validation_and_optional_edges: bool = and {
    validation_errors == compute_validation_errors(raw_cards),
    validation_errors.forall(e => e.field == "title" or e.field == "url" or e.field == "evidence"),
  }

  // 2. Two-channel non-destructive semantics:
  //    - toggle and reweight never mutate my_order
  //    - closed and draft subjects are absent from both channels
  //    - recommended is always sorted by effective_score (active concern first, then weight)
  val inv_two_channel_non_destructive: bool = and {
    (last_action == "toggle" or last_action == "reweight") implies (my_order == prev_my_order),
    my_order.indices().forall(i => is_eligible_for_deck(card_by_id(raw_cards, my_order[i]))),
    recommended.indices().forall(i => is_eligible_for_deck(card_by_id(raw_cards, recommended[i]))),
    recommended == compute_recommended(my_order, raw_cards, active_concern),
  }

  // 3. Atomic answer & append-only attention ledger:
  //    - ledger is strictly append-only (monotonic length, prefix preserved)
  //    - every answered card is removed from both channels AND has a matching card_answered event
  //    - carry_forward_deficit is non-negative for all concerns
  val inv_atomic_answer_and_append_only_ledger: bool = and {
    ledger.length() >= prev_ledger.length(),
    prev_ledger.indices().forall(i => ledger[i] == prev_ledger[i]),
    answered_cards.forall(cid => and {
      my_order.select(x => x == cid).length() == 0,
      recommended.select(x => x == cid).length() == 0,
      ledger.indices().exists(i =>
        ledger[i].kind == "card_answered"
        and ledger[i].card_id == cid
        and CONCERNS.contains(ledger[i].concern)
      ),
    }),
    CONCERNS.forall(c => carry_forward_deficit.get(c) >= 0),
  }

  // 4. Stack-as-unit & entity folding:
  //    - at most 1 merge point per stack
  //    - direct-user vs team review_kind is always distinct and valid
  //    - when fold_linked_entities is true and a bug is linked, exactly 1 combined card
  //      carrying both links and the higher weight is rendered (no duplicate card)
  val inv_stack_as_unit_and_folding: bool = and {
    stack_unit.merge_points <= 1,
    raw_cards.forall(c => c.review_kind == "direct" or c.review_kind == "team"),
    (fold_linked_entities and stack_unit.linked_bug_id != "") implies and {
      rendered_stack_cards.size() == 1,
      rendered_stack_cards.forall(rc => and {
        rc.carries_stack,
        rc.carries_bug,
        rc.weight == max_int(stack_unit.weight, stack_unit.linked_bug_weight),
      }),
    },
    (not(fold_linked_entities) and stack_unit.linked_bug_id != "") implies
      rendered_stack_cards.size() == 2,
  }

  // 5. Completeness (#551): all 8 canonical dashboard components tracked.
  val inv_completeness_551: bool =
    component_registry == CANONICAL_COMPONENTS

  // 6. Generic card policy rules:
  //    (1) Evidence travels with the card (no card in deck missing required evidence)
  //    (2) Pre-card policy settlement logs policy.settled and NEVER enters the deck
  //    (3) Forbidden card kinds NEVER enter the deck (refused and logged as card.refused)
  //    (4) Outbound posts require a draft-yes card with explicit 'y' answer in ledger
  val inv_card_policy_rules: bool = and {
    my_order.indices().forall(i => {
      val c = card_by_id(raw_cards, my_order[i])
      not(c.requires_evidence) or c.has_evidence
    }),
    recommended.indices().forall(i => {
      val c = card_by_id(raw_cards, recommended[i])
      not(c.requires_evidence) or c.has_evidence
    }),
    settled_items.forall(sid => and {
      my_order.select(x => x == sid).length() == 0,
      recommended.select(x => x == sid).length() == 0,
      ledger.indices().exists(i =>
        ledger[i].kind == "policy.settled" and ledger[i].card_id == sid
      ),
    }),
    my_order.indices().forall(i =>
      not(FORBIDDEN_KINDS.contains(card_by_id(raw_cards, my_order[i]).kind))
    ),
    recommended.indices().forall(i =>
      not(FORBIDDEN_KINDS.contains(card_by_id(raw_cards, recommended[i]).kind))
    ),
    refused_cards.forall(cid => and {
      my_order.select(x => x == cid).length() == 0,
      recommended.select(x => x == cid).length() == 0,
      ledger.indices().exists(i =>
        ledger[i].kind == "card.refused" and ledger[i].card_id == cid
      ),
    }),
    posted_outbound.forall(cid => and {
      card_by_id(raw_cards, cid).kind == "draft-yes",
      ledger.indices().exists(i =>
        ledger[i].kind == "card_answered"
        and ledger[i].card_id == cid
        and ledger[i].answer == "y"
      ),
    }),
  }

  val inv_all: bool = and {
    inv_batch_validation_and_optional_edges,
    inv_two_channel_non_destructive,
    inv_atomic_answer_and_append_only_ledger,
    inv_stack_as_unit_and_folding,
    inv_completeness_551,
    inv_card_policy_rules,
  }
}
