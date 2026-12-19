// Unified Level 2 Quint model for e0da/tau#551 + #550:
// (A) Component maturity & completeness (computed level and confidence from evidence)
// (B) PR & Outbound Gate: (a) max 1 open draft unit/agent (deadlock-free ready),
//     (b) runtime-code model+spec+completeness (no stateful Level-1 exemption),
//     (c) anti-hedging deferral scan (refused unless maintainer quote attributed),
//     (d) public-repo outbound deny-list filter (fail-closed).

module maturity_spine_gate {
  // --- Canonical constants ---
  val COMPONENTS: Set[str] = Set("completeness", "manifest", "report", "gate")
  val LEVELS: Set[str] = Set("stub", "modeled", "tested", "proven")
  val AGENTS: Set[str] = Set("agent_a", "agent_b")
  val OUTBOUND_KINDS: Set[str] = Set("issue", "pr", "comment", "commit", "push")

  // --- Types ---
  // Manifest stores only identity, node_path, and evidence.
  // Level and confidence are strictly computed, never hand-entered.
  type ManifestEntry = {
    id: str,
    system: str,
    node_path: str,
    has_model: bool,
    has_spec: bool,
    has_tests: bool,
    has_traces: bool,
    mutation_score: int,
    ci_green_runs: int,
    evidence_fresh: bool,
  }

  type Pr = {
    id: int,
    agent: str,
    unit_id: int,
    status: str, // "draft" | "ready" | "merged"
    is_runtime_code: bool,
    is_stateful_subsystem: bool,
    has_linked_model: bool,
    has_linked_spec: bool,
    spec_has_precedent: bool,
    level1_exempt_claimed: bool,
    has_stateless_reason_and_prop_test: bool,
    completeness_passed: bool,
    has_deferral_phrase: bool,
    has_maintainer_quote: bool,
    outbound_deny_match: bool,
  }

  type OutboundEvent = {
    id: int,
    kind: str,
    target_public: bool,
    deny_list_match: bool,
  }

  // --- State variables ---
  var manifest: str -> ManifestEntry
  var existing_nodes: Set[str]
  var reported_level: str -> str
  var reported_confidence: str -> int
  var prs: Set[Pr]
  var next_pr_id: int
  var published_outbound: Set[OutboundEvent]
  var next_outbound_id: int
  var allow_ready_on_pileup: bool

  // --- Pure helpers: Part (A) Maturity & Completeness ---
  pure def level_rank(lvl: str): int =
    if (lvl == "proven") 3
    else if (lvl == "tested") 2
    else if (lvl == "modeled") 1
    else 0

  pure def obligations_met(e: ManifestEntry, lvl: str): bool =
    if (lvl == "proven")
      e.has_model and e.has_spec and e.has_tests and e.has_traces
        and e.mutation_score >= 80 and e.ci_green_runs >= 1
    else if (lvl == "tested")
      e.has_model and e.has_spec and e.has_tests
    else if (lvl == "modeled")
      e.has_model and e.has_spec
    else
      true

  pure def computed_level(e: ManifestEntry): str =
    if (obligations_met(e, "proven")) "proven"
    else if (obligations_met(e, "tested")) "tested"
    else if (obligations_met(e, "modeled")) "modeled"
    else "stub"

  pure def computed_confidence(e: ManifestEntry): int = {
    val model_pts = if (e.has_model and e.has_spec) 25 else 0
    val test_pts = if (e.has_tests) 25 else 0
    val trace_pts = if (e.has_traces) 15 else 0
    val mut_pts = if (e.mutation_score >= 80) 15 else (if (e.mutation_score >= 50) 8 else 0)
    val ci_pts = if (e.ci_green_runs >= 2) 10 else (if (e.ci_green_runs >= 1) 5 else 0)
    val fresh_pts = if (e.evidence_fresh) 10 else 0
    model_pts + test_pts + trace_pts + mut_pts + ci_pts + fresh_pts
  }

  pure def is_complete(m: str -> ManifestEntry, nodes: Set[str]): bool =
    COMPONENTS.forall(c => m.keys().contains(c) and nodes.contains(m.get(c).node_path))

  pure def initial_entry(c: str): ManifestEntry = {
    id: c,
    system: "maturity-spine-gate",
    node_path: c,
    has_model: false,
    has_spec: false,
    has_tests: false,
    has_traces: false,
    mutation_score: 0,
    ci_green_runs: 0,
    evidence_fresh: false,
  }

  // --- Pure helpers: Part (B) PR & Outbound Gate ---
  pure def open_draft_units(all_prs: Set[Pr], ag: str): Set[int] =
    all_prs.filter(p => p.agent == ag and p.status == "draft").map(p => p.unit_id)

  pure def is_oldest_draft_unit(all_prs: Set[Pr], ag: str, uid: int): bool = {
    val units = open_draft_units(all_prs, ag)
    units.contains(uid) and units.forall(other => uid <= other)
  }

  pure def gate_a_create_ok(all_prs: Set[Pr], ag: str, uid: int): bool = {
    val units = open_draft_units(all_prs, ag)
    units.size() == 0 or units.contains(uid)
  }

  pure def gate_a_ready_ok(all_prs: Set[Pr], p: Pr, allow_pileup_drain: bool): bool = {
    val units = open_draft_units(all_prs, p.agent)
    if (units.size() <= 1) units.contains(p.unit_id)
    else allow_pileup_drain and is_oldest_draft_unit(all_prs, p.agent, p.unit_id)
  }

  pure def spec_complete(p: Pr): bool =
    p.has_linked_spec and p.spec_has_precedent

  pure def gate_b_ok(p: Pr, complete: bool): bool =
    if (not(p.is_runtime_code)) true
    else if (p.level1_exempt_claimed)
      not(p.is_stateful_subsystem) and p.has_stateless_reason_and_prop_test
    else
      p.has_linked_model and spec_complete(p) and p.completeness_passed and complete

  pure def gate_c_ok(p: Pr): bool =
    p.has_deferral_phrase implies p.has_maintainer_quote

  pure def gate_d_pr_ok(p: Pr): bool =
    not(p.outbound_deny_match)

  pure def gate_d_outbound_ok(ev: OutboundEvent): bool =
    ev.target_public implies not(ev.deny_list_match)

  pure def all_ready_gates_ok(all_prs: Set[Pr], p: Pr, complete: bool, allow_pileup_drain: bool): bool =
    p.status == "draft"
      and gate_a_ready_ok(all_prs, p, allow_pileup_drain)
      and gate_b_ok(p, complete)
      and gate_c_ok(p)
      and gate_d_pr_ok(p)

  // --- Initial state ---
  action init = {
    val m0 = COMPONENTS.mapBy(c => initial_entry(c))
    all {
      manifest' = m0,
      existing_nodes' = COMPONENTS,
      reported_level' = COMPONENTS.mapBy(c => computed_level(m0.get(c))),
      reported_confidence' = COMPONENTS.mapBy(c => computed_confidence(m0.get(c))),
      prs' = Set(),
      next_pr_id' = 1,
      published_outbound' = Set(),
      next_outbound_id' = 1,
      allow_ready_on_pileup' = true,
    }
  }

  // --- Actions: Part (A) Evidence updates ---
  action update_evidence = {
    nondet c = COMPONENTS.oneOf()
    val cur = manifest.get(c)
    nondet add_model_spec = Set(false, true).oneOf()
    nondet add_tests = Set(false, true).oneOf()
    nondet add_traces = Set(false, true).oneOf()
    nondet new_mut = Set(cur.mutation_score, 50, 80, 95).oneOf()
    nondet new_ci = Set(cur.ci_green_runs, 1, 2).oneOf()
    nondet fresh = Set(false, true).oneOf()
    val next_entry: ManifestEntry = {
      ...cur,
      has_model: cur.has_model or add_model_spec,
      has_spec: cur.has_spec or add_model_spec,
      has_tests: cur.has_tests or add_tests,
      has_traces: cur.has_traces or add_traces,
      mutation_score: if (new_mut > cur.mutation_score) new_mut else cur.mutation_score,
      ci_green_runs: if (new_ci > cur.ci_green_runs) new_ci else cur.ci_green_runs,
      evidence_fresh: fresh,
    }
    all {
      manifest' = manifest.put(c, next_entry),
      reported_level' = reported_level.put(c, computed_level(next_entry)),
      reported_confidence' = reported_confidence.put(c, computed_confidence(next_entry)),
      existing_nodes' = existing_nodes,
      prs' = prs,
      next_pr_id' = next_pr_id,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    }
  }

  // --- Actions: Part (B) PR & Outbound Gate ---
  action create_pr = {
    nondet ag = AGENTS.oneOf()
    nondet join_existing_stack = Set(false, true).oneOf()
    val existing_units = open_draft_units(prs, ag)
    val uid = if (join_existing_stack and existing_units.size() > 0)
                existing_units.fold(999999, (acc, u) => if (u < acc) u else acc)
              else
                next_pr_id
    nondet runtime = Set(false, true).oneOf()
    nondet stateful = Set(false, true).oneOf()
    nondet linked_model = Set(false, true).oneOf()
    nondet linked_spec = Set(false, true).oneOf()
    nondet spec_precedent = Set(false, true).oneOf()
    nondet l1_exempt = Set(false, true).oneOf()
    nondet stateless_proof = Set(false, true).oneOf()
    nondet deferral = Set(false, true).oneOf()
    nondet quote = Set(false, true).oneOf()
    nondet deny_match = Set(false, true).oneOf()
    val candidate: Pr = {
      id: next_pr_id,
      agent: ag,
      unit_id: uid,
      status: "draft",
      is_runtime_code: runtime,
      is_stateful_subsystem: stateful,
      has_linked_model: linked_model,
      has_linked_spec: linked_spec,
      spec_has_precedent: spec_precedent,
      level1_exempt_claimed: l1_exempt,
      has_stateless_reason_and_prop_test: stateless_proof,
      completeness_passed: is_complete(manifest, existing_nodes),
      has_deferral_phrase: deferral,
      has_maintainer_quote: quote,
      outbound_deny_match: deny_match,
    }
    all {
      next_pr_id <= 6,
      gate_a_create_ok(prs, ag, uid),
      gate_c_ok(candidate),
      gate_d_pr_ok(candidate),
      prs' = prs.union(Set(candidate)),
      next_pr_id' = next_pr_id + 1,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      published_outbound' = published_outbound,
      next_outbound_id' = next_outbound_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    }
  }

  action ready_pr = {
    val complete = is_complete(manifest, existing_nodes)
    val eligible = prs.filter(p => all_ready_gates_ok(prs, p, complete, allow_ready_on_pileup))
    all {
      eligible.size() > 0,
      nondet p = eligible.oneOf()
      val updated = { ...p, status: "ready" }
      all {
        prs' = prs.exclude(Set(p)).union(Set(updated)),
        manifest' = manifest,
        existing_nodes' = existing_nodes,
        reported_level' = reported_level,
        reported_confidence' = reported_confidence,
        next_pr_id' = next_pr_id,
        published_outbound' = published_outbound,
        next_outbound_id' = next_outbound_id,
        allow_ready_on_pileup' = allow_ready_on_pileup,
      }
    }
  }

  action merge_pr = {
    val ready_prs = prs.filter(p => p.status == "ready")
    all {
      ready_prs.size() > 0,
      nondet p = ready_prs.oneOf()
      val updated = { ...p, status: "merged" }
      all {
        prs' = prs.exclude(Set(p)).union(Set(updated)),
        manifest' = manifest,
        existing_nodes' = existing_nodes,
        reported_level' = reported_level,
        reported_confidence' = reported_confidence,
        next_pr_id' = next_pr_id,
        published_outbound' = published_outbound,
        next_outbound_id' = next_outbound_id,
        allow_ready_on_pileup' = allow_ready_on_pileup,
      }
    }
  }

  action publish_outbound = {
    nondet k = OUTBOUND_KINDS.oneOf()
    nondet pub = Set(false, true).oneOf()
    nondet deny = Set(false, true).oneOf()
    val ev: OutboundEvent = {
      id: next_outbound_id,
      kind: k,
      target_public: pub,
      deny_list_match: deny,
    }
    all {
      next_outbound_id <= 6,
      gate_d_outbound_ok(ev),
      published_outbound' = published_outbound.union(Set(ev)),
      next_outbound_id' = next_outbound_id + 1,
      manifest' = manifest,
      existing_nodes' = existing_nodes,
      reported_level' = reported_level,
      reported_confidence' = reported_confidence,
      prs' = prs,
      next_pr_id' = next_pr_id,
      allow_ready_on_pileup' = allow_ready_on_pileup,
    }
  }

  action step = any {
    update_evidence,
    create_pr,
    ready_pr,
    merge_pr,
    publish_outbound,
  }

  // --- Safety & Deadlock-Freedom Invariants ---

  // (A1) Completeness: every modeled component has a manifest entry and an existing node.
  val inv_completeness: bool =
    is_complete(manifest, existing_nodes)

  // (A2) Exact-level soundness: reported level == highest level whose evidence obligations are met.
  val inv_exact_level_soundness: bool =
    manifest.keys().forall(c => {
      val e = manifest.get(c)
      val lvl = reported_level.get(c)
      lvl == computed_level(e)
        and obligations_met(e, lvl)
        and LEVELS.forall(other => obligations_met(e, other) implies level_rank(other) <= level_rank(lvl))
    })

  // (A3) Confidence monotonicity wrt evidence and recency:
  // adding any evidence or marking evidence fresh never decreases computed confidence,
  // and reported_confidence always equals computed_confidence.
  val inv_confidence_monotonicity: bool =
    manifest.keys().forall(c => {
      val e = manifest.get(c)
      val base = computed_confidence(e)
      reported_confidence.get(c) == base
        and computed_confidence({ ...e, has_model: true, has_spec: true }) >= base
        and computed_confidence({ ...e, has_tests: true }) >= base
        and computed_confidence({ ...e, has_traces: true }) >= base
        and computed_confidence({ ...e, mutation_score: 90 }) >= base
        and computed_confidence({ ...e, ci_green_runs: e.ci_green_runs + 1 }) >= base
        and computed_confidence({ ...e, evidence_fresh: true }) >= base
    })

  // (B1a) Gate (a): at most 1 open not-ready (draft) PR unit per agent.
  val inv_max_one_draft_unit: bool =
    AGENTS.forall(ag => open_draft_units(prs, ag).size() <= 1)

  // (B1b) Deadlock-freedom on ready: whenever an agent has any draft PR whose (b)(c)(d) gates pass,
  // at least one draft PR for that agent is eligible to transition to ready (via oldest/downstack unit).
  val inv_deadlock_free: bool = {
    val complete = is_complete(manifest, existing_nodes)
    AGENTS.forall(ag => {
      val gate_bcd_drafts = prs.filter(p =>
        p.agent == ag and p.status == "draft"
          and gate_b_ok(p, complete) and gate_c_ok(p) and gate_d_pr_ok(p)
      )
      gate_bcd_drafts.size() > 0 implies
        prs.exists(p => p.agent == ag and all_ready_gates_ok(prs, p, complete, allow_ready_on_pileup))
    })
  }

  // (B2a) Gate (b): no unmodeled/incomplete runtime-code PR (or spec missing Precedent) reaches ready/merged.
  val inv_gate_b_runtime_spine: bool =
    prs.forall(p =>
      (p.status != "draft" and p.is_runtime_code and not(p.level1_exempt_claimed)) implies
        (p.has_linked_model and spec_complete(p) and p.completeness_passed)
    )

  // (B2b) Gate (b): stateful subsystems never receive a Level-1 exemption.
  val inv_gate_b_no_stateful_exemption: bool =
    prs.forall(p =>
      (p.status != "draft" and p.is_runtime_code and p.level1_exempt_claimed) implies
        (not(p.is_stateful_subsystem) and p.has_stateless_reason_and_prop_test)
    )

  // (B3) Gate (c): no unquoted scope-deferring wording in any PR.
  val inv_gate_c_no_unquoted_deferral: bool =
    prs.forall(p => p.has_deferral_phrase implies p.has_maintainer_quote)

  // (B4) Gate (d): public-repo outbound deny-list filter (fail-closed across PRs and all outbound kinds).
  val inv_gate_d_outbound_deny_filter: bool =
    prs.forall(p => not(p.outbound_deny_match))
      and published_outbound.forall(ev => ev.target_public implies not(ev.deny_list_match))

  // Combined safety + deadlock-freedom invariant
  val inv_all: bool =
    inv_completeness
      and inv_exact_level_soundness
      and inv_confidence_monotonicity
      and inv_max_one_draft_unit
      and inv_deadlock_free
      and inv_gate_b_runtime_spine
      and inv_gate_b_no_stateful_exemption
      and inv_gate_c_no_unquoted_deferral
      and inv_gate_d_outbound_deny_filter
}
