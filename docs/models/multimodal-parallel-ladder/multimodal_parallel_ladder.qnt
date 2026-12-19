// Level 2 Quint Model: Multimodal Parallel Classifier Ladder, Stage-Substance Gate, and Classification Telemetry (e0da/tau#583 + #584 + #596)
//
// Models:
//   (1) SystemOne primitive & probability soundness (noul, choice, score)
//   (2) Shared-state multi-question bundle order and completeness
//   (3) Bounded parallel batch concurrency, deterministic input ordering, and human-review routing
//   (4) Model-identity fail-closed gate via GET /v1/models
//   (5) Advisory vision rung gating (screenshot_caption non-blocking below 95/95)
//   (6) Stage-substance gate soundness (#584)
//   (7) Score center-MAD confidence soundness & symmetry (#596)
//   (8) Cache-scope-isolated classification telemetry (#596)
//   (9) Same-scope GitHub outcome join & idempotent case promotion (#596)

module multimodal_parallel_ladder {
  // -------------------------------------------------------------------------
  // Constants & Types
  // -------------------------------------------------------------------------

  pure val PRECISION_FLOOR: int = 95
  pure val RECALL_FLOOR: int = 95
  pure val ABSTAIN_LABEL: str = "abstain"
  pure val PRIMITIVES: Set[str] = Set("noul", "choice", "score")
  pure val MODELS: Set[str] = Set("OneJev1.6-4B", "OneJev1.6-9B")
  pure val MAX_CONCURRENCY_LIMIT: int = 4
  pure val CACHE_SCOPES: Set[str] = Set("public", "private_ring", "principal")

  type SystemOneDecision = {
    primitive: str,         // "noul" | "choice" | "score"
    prob_a: int,            // for noul: p_yes; for choice/score: first bucket
    prob_b: int,            // for choice/score: second bucket
    prob_c: int,            // for choice/score: third bucket
    max_prob: int,
    min_confidence: int,
    abstained: bool,
    predicted: str,
  }

  type BundleEval = {
    shared_state_id: int,
    requested_qids: List[int],
    emitted_qids: List[int],
  }

  type FileBatchItem = {
    file_id: int,
    max_prob: int,
    min_confidence: int,
    abstained: bool,
    high_risk: bool,
    routed_to_review: bool,
  }

  type BatchRun = {
    max_concurrency: int,
    peak_in_flight: int,
    input_file_ids: List[int],
    emitted_file_ids: List[int],
    items: Set[FileBatchItem],
  }

  type ModelIdentityCheck = {
    expected_model: str,
    models_reachable: bool,
    served_model: str,
    rung_status: str,       // "passed" | "unavailable" | "wrong_model"
  }

  type VisionRungEval = {
    calibrated: bool,
    precision: int,
    recall: int,
    flagged: bool,
    blocked: bool,
  }

  type StageSubstanceEval = {
    req_count: int,
    unsourced_count: int,
    unmapped_count: int,
    real_system_count: int,
    has_precedent: bool,
    passed: bool,
  }

  type ScoreEval = {
    p0: int,
    p1: int,
    p2: int,
    p3: int,
    expected_scaled: int,
    confidence: int,
    mirror_confidence: int,
  }

  type TelemetryRecord = {
    record_id: int,
    cache_scope: str,
    store_scope: str,
    content_hash: int,
    pr_head: int,
    file_id: int,
    task_id: int,
  }

  type OutcomeJoin = {
    record_id: int,
    record_scope: str,
    outcome_scope: str,
    record_pr_head: int,
    outcome_pr_head: int,
    record_file_id: int,
    outcome_file_id: int,
    record_task_id: int,
    outcome_task_id: int,
  }

  type PromotedCase = {
    case_id: int,
    source_record_id: int,
    provenance_present: bool,
  }

  // -------------------------------------------------------------------------
  // Pure helpers
  // -------------------------------------------------------------------------

  pure def valid_primitive_decision(d: SystemOneDecision): bool =
    and {
      PRIMITIVES.contains(d.primitive),
      0 <= d.max_prob and d.max_prob <= 100,
      0 <= d.min_confidence and d.min_confidence <= 100,
      d.abstained == (d.max_prob < d.min_confidence),
      d.abstained implies (d.predicted == ABSTAIN_LABEL),
      if (d.primitive == "noul") {
        0 <= d.prob_a and d.prob_a <= 100
      } else {
        and {
          0 <= d.prob_a and 0 <= d.prob_b and 0 <= d.prob_c,
          d.prob_a + d.prob_b + d.prob_c == 100,
        }
      },
    }

  pure def needs_human_review(fb_item: FileBatchItem): bool =
    or {
      fb_item.abstained,
      fb_item.max_prob < fb_item.min_confidence,
      fb_item.high_risk,
    }

  pure def vision_can_block(v: VisionRungEval): bool =
    and {
      v.calibrated,
      v.precision >= PRECISION_FLOOR,
      v.recall >= RECALL_FLOOR,
    }

  pure def substance_criteria_met(s: StageSubstanceEval): bool =
    and {
      s.req_count > 0,
      s.unsourced_count == 0,
      s.unmapped_count == 0,
      s.real_system_count >= 1,
      s.has_precedent,
    }

  pure def abs_int(x: int): int = if (x >= 0) x else -x

  pure def score_mode4(p0: int, p1: int, p2: int, p3: int): int =
    if (p0 >= p1 and p0 >= p2 and p0 >= p3) 0
    else if (p1 >= p2 and p1 >= p3) 1
    else if (p2 >= p3) 2
    else 3

  pure def score_center_mad_conf4(p0: int, p1: int, p2: int, p3: int): int = {
    val m = score_mode4(p0, p1, p2, p3)
    val mad = p0 * abs_int(0 - m) + p1 * abs_int(1 - m) + p2 * abs_int(2 - m) + p3 * abs_int(3 - m)
    if (mad >= 100) 0 else 100 - mad
  }

  pure def score_expected4(p0: int, p1: int, p2: int, p3: int): int =
    p1 + 2 * p2 + 3 * p3

  // -------------------------------------------------------------------------
  // State variables
  // -------------------------------------------------------------------------

  var decisions: Set[SystemOneDecision]
  var bundles: Set[BundleEval]
  var batches: Set[BatchRun]
  var in_flight: int
  var max_concurrency: int
  var identity_checks: Set[ModelIdentityCheck]
  var vision_evals: Set[VisionRungEval]
  var stage_evals: Set[StageSubstanceEval]
  var score_evals: Set[ScoreEval]
  var telemetry_records: Set[TelemetryRecord]
  var outcome_joins: Set[OutcomeJoin]
  var promoted_cases: Set[PromotedCase]
  var promoted_entry_count: int

  // -------------------------------------------------------------------------
  // Init
  // -------------------------------------------------------------------------

  action init = all {
    decisions' = Set(),
    bundles' = Set(),
    batches' = Set(),
    in_flight' = 0,
    max_concurrency' = 2,
    identity_checks' = Set(),
    vision_evals' = Set(),
    stage_evals' = Set(),
    score_evals' = Set(),
    telemetry_records' = Set(),
    outcome_joins' = Set(),
    promoted_cases' = Set(),
    promoted_entry_count' = 0,
  }

  // -------------------------------------------------------------------------
  // Transitions
  // -------------------------------------------------------------------------

  action eval_noul = {
    nondet p_yes = oneOf(Set(20, 60, 92))
    nondet min_conf = oneOf(Set(75, 85))
    val max_p = if (p_yes >= 50) p_yes else (100 - p_yes)
    val abst = max_p < min_conf
    val pred = if (abst) ABSTAIN_LABEL else if (p_yes >= 50) "yes" else "no"
    val d = {
      primitive: "noul",
      prob_a: p_yes,
      prob_b: 0,
      prob_c: 0,
      max_prob: max_p,
      min_confidence: min_conf,
      abstained: abst,
      predicted: pred,
    }
    all {
      decisions' = decisions.union(Set(d)),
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

  action eval_choice_or_score = {
    nondet prim = oneOf(Set("choice", "score"))
    nondet pa = oneOf(Set(10, 40, 80))
    nondet pb = oneOf(Set(10, 20))
    val pc = 100 - pa - pb
    val max_p = if (pa >= pb and pa >= pc) pa else if (pb >= pc) pb else pc
    nondet min_conf = oneOf(Set(50, 75))
    val abst = max_p < min_conf
    val pred = if (abst) ABSTAIN_LABEL else "opt_a"
    val d = {
      primitive: prim,
      prob_a: pa,
      prob_b: pb,
      prob_c: pc,
      max_prob: max_p,
      min_confidence: min_conf,
      abstained: abst,
      predicted: pred,
    }
    all {
      decisions' = decisions.union(Set(d)),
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

  action eval_bundle = {
    nondet state_id = oneOf(Set(1, 2))
    val qids = [1, 2, 3]
    val b = {
      shared_state_id: state_id,
      requested_qids: qids,
      emitted_qids: qids,
    }
    all {
      decisions' = decisions,
      bundles' = bundles.union(Set(b)),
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

  action start_batch_worker = all {
    in_flight < max_concurrency,
    decisions' = decisions,
    bundles' = bundles,
    batches' = batches,
    in_flight' = in_flight + 1,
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

  action finish_batch_worker = all {
    in_flight > 0,
    decisions' = decisions,
    bundles' = bundles,
    batches' = batches,
    in_flight' = in_flight - 1,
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

  action complete_parallel_batch = {
    nondet max_p = oneOf(Set(60, 92))
    nondet high_risk = oneOf(Set(true, false))
    val min_conf = 80
    val abst = max_p < min_conf
    val route = abst or (max_p < min_conf) or high_risk
    val item1 = {
      file_id: 1,
      max_prob: max_p,
      min_confidence: min_conf,
      abstained: abst,
      high_risk: high_risk,
      routed_to_review: route,
    }
    val item2 = {
      file_id: 2,
      max_prob: 95,
      min_confidence: min_conf,
      abstained: false,
      high_risk: false,
      routed_to_review: false,
    }
    val batch_run = {
      max_concurrency: max_concurrency,
      peak_in_flight: max_concurrency,
      input_file_ids: [1, 2],
      emitted_file_ids: [1, 2],
      items: Set(item1, item2),
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches.union(Set(batch_run)),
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

  action check_model_identity = {
    nondet expected = oneOf(MODELS)
    nondet reachable = oneOf(Set(true, false))
    nondet served = oneOf(MODELS)
    val status =
      if (not(reachable)) "unavailable"
      else if (served != expected) "wrong_model"
      else "passed"
    val chk = {
      expected_model: expected,
      models_reachable: reachable,
      served_model: served,
      rung_status: status,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks.union(Set(chk)),
      vision_evals' = vision_evals,
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  action eval_vision_rung = {
    nondet cal = oneOf(Set(true, false))
    nondet prec = oneOf(Set(88, 96))
    nondet rec = oneOf(Set(90, 97))
    nondet flagged = oneOf(Set(true, false))
    val blocked = cal and (prec >= PRECISION_FLOOR) and (rec >= RECALL_FLOOR) and flagged
    val v = {
      calibrated: cal,
      precision: prec,
      recall: rec,
      flagged: flagged,
      blocked: blocked,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals.union(Set(v)),
      stage_evals' = stage_evals,
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  action eval_stage_substance = {
    nondet reqs = oneOf(Set(0, 11))
    nondet unsourced = oneOf(Set(0, 1))
    nondet unmapped = oneOf(Set(0, 1))
    nondet real_scen = oneOf(Set(0, 3))
    nondet prec = oneOf(Set(true, false))
    val ok = (reqs > 0) and (unsourced == 0) and (unmapped == 0) and (real_scen >= 1) and prec
    val s = {
      req_count: reqs,
      unsourced_count: unsourced,
      unmapped_count: unmapped,
      real_system_count: real_scen,
      has_precedent: prec,
      passed: ok,
    }
    all {
      decisions' = decisions,
      bundles' = bundles,
      batches' = batches,
      in_flight' = in_flight,
      max_concurrency' = max_concurrency,
      identity_checks' = identity_checks,
      vision_evals' = vision_evals,
      stage_evals' = stage_evals.union(Set(s)),
      score_evals' = score_evals,
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  action eval_score_center_mad = {
    nondet dist = oneOf(Set(
      (80, 20, 0, 0),
      (0, 0, 20, 80),
      (10, 70, 15, 5),
      (25, 25, 25, 25),
      (100, 0, 0, 0)
    ))
    val p0 = dist._1
    val p1 = dist._2
    val p2 = dist._3
    val p3 = dist._4
    val ev = {
      p0: p0,
      p1: p1,
      p2: p2,
      p3: p3,
      expected_scaled: score_expected4(p0, p1, p2, p3),
      confidence: score_center_mad_conf4(p0, p1, p2, p3),
      mirror_confidence: score_center_mad_conf4(p3, p2, p1, p0),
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
      score_evals' = score_evals.union(Set(ev)),
      telemetry_records' = telemetry_records,
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  action record_telemetry = {
    nondet rid = oneOf(Set(1, 2, 3))
    nondet scope = oneOf(CACHE_SCOPES)
    nondet chash = oneOf(Set(101, 102))
    nondet head_id = oneOf(Set(10, 20))
    nondet fid = oneOf(Set(1, 2))
    nondet tid = oneOf(Set(1, 2, 3))
    val rec = {
      record_id: rid,
      cache_scope: scope,
      store_scope: scope,
      content_hash: chash,
      pr_head: head_id,
      file_id: fid,
      task_id: tid,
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
      telemetry_records' = telemetry_records.union(Set(rec)),
      outcome_joins' = outcome_joins,
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  action join_outcome = {
    nondet rec = oneOf(telemetry_records)
    val joined = {
      record_id: rec.record_id,
      record_scope: rec.cache_scope,
      outcome_scope: rec.cache_scope,
      record_pr_head: rec.pr_head,
      outcome_pr_head: rec.pr_head,
      record_file_id: rec.file_id,
      outcome_file_id: rec.file_id,
      record_task_id: rec.task_id,
      outcome_task_id: rec.task_id,
    }
    all {
      telemetry_records.size() > 0,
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
      outcome_joins' = outcome_joins.union(Set(joined)),
      promoted_cases' = promoted_cases,
      promoted_entry_count' = promoted_entry_count,
    }
  }

  action promote_case = {
    nondet cid = oneOf(Set(1, 2))
    nondet join_rec = oneOf(outcome_joins)
    val src_id = join_rec.record_id
    val existing_ids = promoted_cases.map(c => c.case_id)
    val already = existing_ids.contains(cid)
    val candidate = {
      case_id: cid,
      source_record_id: src_id,
      provenance_present: true,
    }
    all {
      outcome_joins.size() > 0,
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
      promoted_cases' = if (already) promoted_cases else promoted_cases.union(Set(candidate)),
      promoted_entry_count' = if (already) promoted_entry_count else promoted_entry_count + 1,
    }
  }

  action step = any {
    eval_noul,
    eval_choice_or_score,
    eval_bundle,
    start_batch_worker,
    finish_batch_worker,
    complete_parallel_batch,
    check_model_identity,
    eval_vision_rung,
    eval_stage_substance,
    eval_score_center_mad,
    record_telemetry,
    join_outcome,
    promote_case,
  }

  // -------------------------------------------------------------------------
  // Invariants
  // -------------------------------------------------------------------------

  val inv_systemone_primitive_soundness: bool =
    decisions.forall(d => valid_primitive_decision(d))

  val inv_bundle_order_and_completeness: bool =
    bundles.forall(b =>
      and {
        b.requested_qids.length() > 0,
        b.emitted_qids == b.requested_qids,
      }
    )

  val inv_parallel_batch_and_routing: bool =
    and {
      0 <= in_flight and in_flight <= max_concurrency,
      max_concurrency >= 1 and max_concurrency <= MAX_CONCURRENCY_LIMIT,
      batches.forall(r =>
        and {
          r.peak_in_flight <= r.max_concurrency,
          r.emitted_file_ids == r.input_file_ids,
          r.items.forall(it => needs_human_review(it) implies it.routed_to_review),
        }
      ),
    }

  val inv_model_identity_fail_closed: bool =
    identity_checks.forall(c =>
      c.expected_model != "" implies and {
        not(c.models_reachable) implies (c.rung_status != "passed" and c.rung_status == "unavailable"),
        (c.models_reachable and c.served_model != c.expected_model) implies (c.rung_status != "passed" and c.rung_status == "wrong_model"),
      }
    )

  val inv_advisory_vision_rung: bool =
    vision_evals.forall(v =>
      v.blocked implies vision_can_block(v)
    )

  val inv_stage_substance_gate: bool =
    stage_evals.forall(s =>
      s.passed == substance_criteria_met(s)
    )

  val inv_score_center_mad_soundness: bool =
    score_evals.forall(s =>
      and {
        0 <= s.p0 and 0 <= s.p1 and 0 <= s.p2 and 0 <= s.p3,
        s.p0 + s.p1 + s.p2 + s.p3 == 100,
        0 <= s.confidence and s.confidence <= 100,
        0 <= s.expected_scaled and s.expected_scaled <= 300,
        s.confidence == score_center_mad_conf4(s.p0, s.p1, s.p2, s.p3),
        s.mirror_confidence == score_center_mad_conf4(s.p3, s.p2, s.p1, s.p0),
        s.confidence == s.mirror_confidence,
        s.expected_scaled == score_expected4(s.p0, s.p1, s.p2, s.p3),
      }
    )

  val inv_telemetry_scope_isolation: bool =
    telemetry_records.forall(r =>
      and {
        CACHE_SCOPES.contains(r.cache_scope),
        CACHE_SCOPES.contains(r.store_scope),
        r.store_scope == r.cache_scope,
        (r.cache_scope != "public") implies (r.store_scope != "public"),
      }
    )

  val inv_outcome_join_and_promotion: bool =
    and {
      outcome_joins.forall(j =>
        and {
          j.record_scope == j.outcome_scope,
          j.record_pr_head == j.outcome_pr_head,
          j.record_file_id == j.outcome_file_id,
          j.record_task_id == j.outcome_task_id,
        }
      ),
      promoted_cases.forall(c =>
        and {
          c.provenance_present,
          c.source_record_id > 0,
          outcome_joins.exists(j => j.record_id == c.source_record_id),
        }
      ),
      promoted_cases.map(c => c.case_id).size() == promoted_cases.size(),
      promoted_entry_count == promoted_cases.size(),
    }

  val inv_all: bool = all {
    inv_systemone_primitive_soundness,
    inv_bundle_order_and_completeness,
    inv_parallel_batch_and_routing,
    inv_model_identity_fail_closed,
    inv_advisory_vision_rung,
    inv_stage_substance_gate,
    inv_score_center_mad_soundness,
    inv_telemetry_scope_isolation,
    inv_outcome_join_and_promotion,
  }
}
