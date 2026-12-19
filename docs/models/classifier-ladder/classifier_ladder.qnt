// Level 2 Quint Model: Self-Review Classifier Ladder & Declarative Classifier (e0da/tau#554 + #507)
//
// Models:
//   (1) Abstention and fallback routing soundness (#507 Z3 invariants ported to Quint)
//   (2) Calibration-gated blocking (precision >= 95%, recall >= 95%, overridable upward;
//       below-bar is advisory; abstention never blocks and escalates to cold review)
//   (3) Deterministic-first ordering (deterministic rungs precede classifiers; det failure halts)
//   (4) Content-hash cache soundness & cache_scope isolation (public, private_ring, principal)
//   (5) Pre-review head SHA binding & no false pass when a required rung is unavailable/skipped
//   (6) #551 canonical 7-component completeness hook

module classifier_ladder {
  // -------------------------------------------------------------------------
  // Constants & Types
  // -------------------------------------------------------------------------

  pure val PRECISION_FLOOR: int = 95
  pure val RECALL_FLOOR: int = 95
  pure val ABSTAIN_LABEL: str = "abstain"
  pure val SCOPES: Set[str] = Set("public", "private_ring", "principal")
  pure val SHAS: Set[str] = Set("sha_1", "sha_2")
  pure val CONTENT_HASHES: Set[str] = Set("c_1", "c_2")
  pure val RULE_HASHES: Set[str] = Set("r_1", "r_2")

  pure val CANONICAL_COMPONENTS: Set[str] = Set(
    "classification_schemas",
    "classification_domain",
    "ladder_domain",
    "onejev_adapter",
    "content_hash_cache",
    "ladder_app",
    "ladder_cli"
  )

  type ClassificationDecision = {
    confidence: int,              // per-kind: choice uniform-rescaled, score center-MAD, noul max(p_yes, 1-p_yes)
    min_confidence: int,
    abstained: bool,
    predicted: str,
    route_threshold: int,
    fallback_delegated: bool,
  }

  type RungEval = {
    rung_kind: str,               // "deterministic" | "classifier"
    precision: int,
    recall: int,
    precision_bar: int,
    recall_bar: int,
    calibrated: bool,
    abstained: bool,
    blocked: bool,
    advisory_warning: bool,
    escalated_cold_review: bool,
    status: str,                  // "passed" | "failed" | "advisory" | "unavailable" | "skipped"
  }

  type CacheKey = {
    content_hash: str,
    rule_hash: str,
    cache_scope: str,
  }

  type CacheLookup = {
    key: CacheKey,
    was_in_cache: bool,
    cache_hit: bool,
    invoked_classifier: bool,
    returned_scope: str,
  }

  // -------------------------------------------------------------------------
  // Pure helpers
  // -------------------------------------------------------------------------

  pure def meets_calibration_bar(r: RungEval): bool =
    and {
      r.calibrated,
      r.precision_bar >= PRECISION_FLOOR,
      r.recall_bar >= RECALL_FLOOR,
      r.precision >= r.precision_bar,
      r.recall >= r.recall_bar,
    }

  // -------------------------------------------------------------------------
  // State variables
  // -------------------------------------------------------------------------

  var decisions: Set[ClassificationDecision]
  var rung_evals: Set[RungEval]

  var det_ran: bool
  var det_failed: bool
  var classifier_invoked_this_run: bool
  var backend_available: bool
  var required_rung_unavailable: bool

  var cache_keys: Set[CacheKey]
  var cache_lookups: Set[CacheLookup]

  var current_head_sha: str
  var last_green_sha: str
  var ladder_green: bool
  var pr_ready_granted: bool
  var pr_ready_sha: str

  var manifest_components: Set[str]

  // -------------------------------------------------------------------------
  // Init
  // -------------------------------------------------------------------------

  action init = all {
    decisions' = Set(),
    rung_evals' = Set(),
    det_ran' = false,
    det_failed' = false,
    classifier_invoked_this_run' = false,
    backend_available' = true,
    required_rung_unavailable' = false,
    cache_keys' = Set(),
    cache_lookups' = Set(),
    current_head_sha' = "sha_1",
    last_green_sha' = "",
    ladder_green' = false,
    pr_ready_granted' = false,
    pr_ready_sha' = "",
    manifest_components' = CANONICAL_COMPONENTS,
  }

  // -------------------------------------------------------------------------
  // Actions
  // -------------------------------------------------------------------------

  // New commit advances head SHA, invalidating any prior green ladder & PR-ready state
  action push_new_commit = {
    nondet next_sha = oneOf(SHAS)
    all {
      next_sha != current_head_sha,
      current_head_sha' = next_sha,
      det_ran' = false,
      det_failed' = false,
      classifier_invoked_this_run' = false,
      required_rung_unavailable' = false,
      ladder_green' = false,
      pr_ready_granted' = false,
      pr_ready_sha' = "",
      last_green_sha' = last_green_sha,
      backend_available' = backend_available,
      decisions' = decisions,
      rung_evals' = rung_evals,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      manifest_components' = manifest_components,
    }
  }

  // Toggle classifier backend reachability (e.g., local OneJev online/offline)
  action toggle_backend = all {
    backend_available' = not(backend_available),
    decisions' = decisions,
    rung_evals' = rung_evals,
    det_ran' = det_ran,
    det_failed' = det_failed,
    classifier_invoked_this_run' = classifier_invoked_this_run,
    required_rung_unavailable' = required_rung_unavailable,
    cache_keys' = cache_keys,
    cache_lookups' = cache_lookups,
    current_head_sha' = current_head_sha,
    last_green_sha' = last_green_sha,
    ladder_green' = ladder_green,
    pr_ready_granted' = pr_ready_granted,
    pr_ready_sha' = pr_ready_sha,
    manifest_components' = manifest_components,
  }

  // Evaluate a declarative classifier decision (#507 abstention + fallback routing)
  action classify_decision = {
    nondet conf = oneOf(Set(60, 80, 95))
    nondet min_c = oneOf(Set(75, 90))
    nondet route_t = oneOf(Set(70, 85))
    nondet raw_label = oneOf(Set("pass", "flag"))
    val is_abstained = conf < min_c
    val pred = if (is_abstained) ABSTAIN_LABEL else raw_label
    val delegated = conf < route_t
    val d: ClassificationDecision = {
      confidence: conf,
      min_confidence: min_c,
      abstained: is_abstained,
      predicted: pred,
      route_threshold: route_t,
      fallback_delegated: delegated,
    }
    all {
      decisions' = decisions.union(Set(d)),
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
    }
  }

  // Run deterministic rung first (always runs fail-closed regardless of classifier backend)
  action run_deterministic_rung = {
    nondet passed = oneOf(Set(true, false))
    val ev: RungEval = {
      rung_kind: "deterministic",
      precision: 100,
      recall: 100,
      precision_bar: PRECISION_FLOOR,
      recall_bar: RECALL_FLOOR,
      calibrated: true,
      abstained: false,
      blocked: not(passed),
      advisory_warning: false,
      escalated_cold_review: false,
      status: if (passed) "passed" else "failed",
    }
    all {
      not(det_ran),
      det_ran' = true,
      det_failed' = not(passed),
      classifier_invoked_this_run' = false,
      ladder_green' = false,
      pr_ready_granted' = false,
      pr_ready_sha' = "",
      rung_evals' = rung_evals.union(Set(ev)),
      decisions' = decisions,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      manifest_components' = manifest_components,
    }
  }

  // Run classifier rung after deterministic rung passed (when backend is available)
  action run_classifier_rung_online = {
    nondet prec = oneOf(Set(90, 96))
    nondet rec = oneOf(Set(90, 96))
    nondet p_bar = oneOf(Set(95, 97))
    nondet r_bar = oneOf(Set(95, 97))
    nondet cal = oneOf(Set(true, false))
    nondet abst = oneOf(Set(true, false))
    nondet flagged = oneOf(Set(true, false))
    val bar_met = cal and prec >= p_bar and rec >= r_bar
    val is_blocked = bar_met and not(abst) and flagged
    val is_advisory = abst or not(bar_met)
    val ev: RungEval = {
      rung_kind: "classifier",
      precision: prec,
      recall: rec,
      precision_bar: p_bar,
      recall_bar: r_bar,
      calibrated: cal,
      abstained: abst,
      blocked: is_blocked,
      advisory_warning: abst,
      escalated_cold_review: abst,
      status: if (is_blocked) "failed" else if (is_advisory) "advisory" else "passed",
    }
    val now_green = not(is_blocked) and not(required_rung_unavailable)
    all {
      det_ran,
      not(det_failed),
      backend_available,
      classifier_invoked_this_run' = true,
      rung_evals' = rung_evals.union(Set(ev)),
      ladder_green' = now_green,
      last_green_sha' = if (now_green) current_head_sha else last_green_sha,
      pr_ready_granted' = if (now_green) pr_ready_granted else false,
      pr_ready_sha' = if (now_green) pr_ready_sha else "",
      decisions' = decisions,
      det_ran' = det_ran,
      det_failed' = det_failed,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      manifest_components' = manifest_components,
    }
  }

  // Classifier rung when backend is unreachable: reports unavailable/skipped, never passes
  action run_classifier_rung_offline = {
    nondet st = oneOf(Set("unavailable", "skipped"))
    val ev: RungEval = {
      rung_kind: "classifier",
      precision: 96,
      recall: 96,
      precision_bar: PRECISION_FLOOR,
      recall_bar: RECALL_FLOOR,
      calibrated: true,
      abstained: false,
      blocked: false,
      advisory_warning: false,
      escalated_cold_review: false,
      status: st,
    }
    all {
      det_ran,
      not(det_failed),
      not(backend_available),
      required_rung_unavailable' = true,
      ladder_green' = false,
      pr_ready_granted' = false,
      pr_ready_sha' = "",
      rung_evals' = rung_evals.union(Set(ev)),
      decisions' = decisions,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      cache_keys' = cache_keys,
      cache_lookups' = cache_lookups,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      manifest_components' = manifest_components,
    }
  }

  // Content-hash cache lookup scoped by (content_hash, rule_hash, cache_scope)
  action lookup_cache = {
    nondet ch = oneOf(CONTENT_HASHES)
    nondet rh = oneOf(RULE_HASHES)
    nondet sc = oneOf(SCOPES)
    val k: CacheKey = { content_hash: ch, rule_hash: rh, cache_scope: sc }
    val present = cache_keys.contains(k)
    val l: CacheLookup = {
      key: k,
      was_in_cache: present,
      cache_hit: present,
      invoked_classifier: not(present),
      returned_scope: sc,
    }
    all {
      cache_keys' = cache_keys.union(Set(k)),
      cache_lookups' = cache_lookups.union(Set(l)),
      decisions' = decisions,
      rung_evals' = rung_evals,
      det_ran' = det_ran,
      det_failed' = det_failed,
      classifier_invoked_this_run' = classifier_invoked_this_run,
      backend_available' = backend_available,
      required_rung_unavailable' = required_rung_unavailable,
      current_head_sha' = current_head_sha,
      last_green_sha' = last_green_sha,
      ladder_green' = ladder_green,
      pr_ready_granted' = pr_ready_granted,
      pr_ready_sha' = pr_ready_sha,
      manifest_components' = manifest_components,
    }
  }

  // tau pr ready: granted only when ladder is green for the exact current_head_sha
  // and no required rung was unavailable/skipped
  action request_pr_ready = all {
    ladder_green,
    last_green_sha == current_head_sha,
    not(required_rung_unavailable),
    pr_ready_granted' = true,
    pr_ready_sha' = current_head_sha,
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
    manifest_components' = manifest_components,
  }

  action step = any {
    push_new_commit,
    toggle_backend,
    classify_decision,
    run_deterministic_rung,
    run_classifier_rung_online,
    run_classifier_rung_offline,
    lookup_cache,
    request_pr_ready,
  }

  // -------------------------------------------------------------------------
  // Invariants
  // -------------------------------------------------------------------------

  // (1) #507 abstention and fallback routing soundness
  val inv_abstention_and_fallback_soundness =
    decisions.forall(d => and {
      d.abstained == (d.confidence < d.min_confidence),
      d.abstained implies (d.predicted == ABSTAIN_LABEL),
      d.fallback_delegated == (d.confidence < d.route_threshold),
    })

  // (2) Calibration-gated blocking & Q3(a) non-blocking abstention
  val inv_calibration_gated_blocking =
    rung_evals.forall(r => (r.rung_kind == "classifier") implies and {
      r.precision_bar >= PRECISION_FLOOR,
      r.recall_bar >= RECALL_FLOOR,
      r.blocked implies (meets_calibration_bar(r) and not(r.abstained) and r.status == "failed"),
      not(meets_calibration_bar(r)) implies not(r.blocked),
      r.abstained implies (not(r.blocked) and r.advisory_warning and r.escalated_cold_review),
    })

  // (3) Deterministic-first ordering
  val inv_deterministic_first_ordering = and {
    classifier_invoked_this_run implies det_ran,
    det_failed implies not(classifier_invoked_this_run),
  }

  // (4) Content-hash cache soundness & cache_scope isolation
  val inv_content_hash_cache_soundness =
    cache_lookups.forall(l => and {
      l.was_in_cache implies (l.cache_hit and not(l.invoked_classifier)),
      not(l.was_in_cache) implies (not(l.cache_hit) and l.invoked_classifier),
      l.cache_hit implies (l.returned_scope == l.key.cache_scope),
    })

  // (5) Pre-review head SHA binding & Q4 no false pass on unavailable/skipped rung
  val inv_pre_review_head_sha_and_no_false_pass = and {
    ladder_green implies (not(required_rung_unavailable) and det_ran and not(det_failed)),
    pr_ready_granted implies and {
      ladder_green,
      pr_ready_sha == current_head_sha,
      last_green_sha == current_head_sha,
      not(required_rung_unavailable),
    },
  }

  // (6) #551 completeness hook: all 7 canonical components tracked
  val inv_completeness_551 =
    CANONICAL_COMPONENTS.subseteq(manifest_components)

  val inv_all = and {
    inv_abstention_and_fallback_soundness,
    inv_calibration_gated_blocking,
    inv_deterministic_first_ordering,
    inv_content_hash_cache_soundness,
    inv_pre_review_head_sha_and_no_false_pass,
    inv_completeness_551,
  }
}
