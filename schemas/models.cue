package schemas

// The executable models registry (Part of #617).
// Binds every formal model in docs/models/ to its doc, Quint specs in models/,
// schemas, vocabulary terms (TEP-3), architecture ports (TEP-4), and verified invariants.

#ModelStatus: "prose-only" | "simulated" | "model_checked" | "bounded_symbolic" | "inductive" | "lean_proved" | "verified"

#ParityBinding: {
	schema:     string & !=""
	cue_def:    string & !=""
	qnt_file:   string & !=""
	qnt_symbol: string & !=""
	case_map?:  {[string]: string & !=""}
}

#FailureMode: {
	id:               string & !=""
	fault:            string & !=""
	defect_action:    string & !=""
	broken_invariant: string & !=""
	routing_guard:    string & !=""
	mitigated_action: string & !=""
	progress_witness: string & !=""
}

_vocab_names: {
	for _, t in vocabulary.terms {(t.pref_label): true}
	for k, _ in vocabulary.terms {(k): true}
	for k, _ in vocabulary.resources {(k): true}
	for k, _ in vocabulary.events {(k): true}
}

#ModelEntry: {
	id:                  string & !=""
	title:               string & !=""
	doc?:                string & !=""
	adr?:                =~"^#[1-9][0-9]*$"
	status:              #ModelStatus
	qnt?:                string & !=""
	defects_qnt?:        string & !=""
	modules?:            [...(string & !="")]
	schemas:             [...(string & !="")]
	implementations?:    [...(string & !="")]
	itf_drivers?:        [...(string & !="")]
	terms:               [...or([for k, _ in _vocab_names {k}])]
	ports:               [...or([for p, _ in architecture.ports {p}])]
	invariants:          [...(string & !="")]
	conformance_bridge?: string & !=""
	exploratory?:        bool
	parity?:             [...#ParityBinding]
	failure_modes?:      [...#FailureMode]

	if doc == _|_ {
		adr!: =~"^#[1-9][0-9]*$"
	}
	if status == "prose-only" {
		invariants: []
	}
	if status != "prose-only" {
		qnt: string & !=""
	}
	if status == "verified" {
		invariants: [string & !="", ...(string & !="")]
	}
	if failure_modes != _|_ {
		if len(failure_modes) > 0 {
			defects_qnt: string & !=""
		}
	}
}

#ModelsRegistry: [string]~(K,_): #ModelEntry & {id: K}

models: #ModelsRegistry & {
	"0001": {
		title:           "Software Channel Inheritance & Context Precedence"
		doc:             "docs/models/0001-software-channels.md"
		status:          "verified"
		qnt:             "models/software_channels/software_channels.qnt"
		schemas:         ["schemas/channels.cue"]
		implementations: ["py/tau/domain/channels.py"]
		terms:           ["Channel", "Scope", "Config"]
		ports:           ["config", "env"]
		invariants:      ["inv_precedence", "inv_acyclic", "inv_all"]
	}
	"0002": {
		title:           "Release Pipeline & Tag Invariants"
		doc:             "docs/models/0002-release-pipeline.md"
		status:          "verified"
		qnt:             "models/release_pipeline/release_pipeline.qnt"
		schemas:         []
		implementations: ["py/tau/domain/release.py", "py/tau/domain/overlay_pin.py"]
		terms:           ["release", "formula", "Provenance / Attestation"]
		ports:           ["build", "git", "forge"]
		invariants:      ["inv_monotonic", "inv_digest", "inv_all"]
	}
	"0003": {
		title:           "ChatGPT Export DAG & Atomic Bundle Invariants"
		doc:             "docs/models/0003-chatgpt-export.md"
		status:          "verified"
		qnt:             "models/chatgpt_export/chatgpt_export.qnt"
		schemas:         []
		implementations: ["py/tau/domain/chatgpt.py"]
		terms:           ["chatgpt", "bundle", "conversation"]
		ports:           ["chatgpt", "browser", "archive"]
		invariants:      ["inv_accounting", "inv_atomic", "inv_acyclic", "inv_all"]
	}
	"0004": {
		title:           "Semantic Config Precedence & Context Isolation"
		doc:             "docs/models/0004-config-precedence.md"
		status:          "verified"
		qnt:             "models/config_precedence/config_precedence.qnt"
		schemas:         []
		implementations: ["py/tau/domain/config.py"]
		terms:           ["Config", "Config level", "Scope", "Env"]
		ports:           ["config", "env"]
		invariants:      ["inv_precedence", "inv_coherence", "inv_isolation", "inv_all"]
	}
	"0005": {
		title:           "Causal Graph & Pinned Provenance"
		doc:             "docs/models/0005-causal-graph.md"
		status:          "verified"
		qnt:             "models/causal_graph/causal_graph.qnt"
		schemas:         ["schemas/doc-frontmatter.cue"]
		implementations: ["py/tau/domain/docs.py"]
		terms:           ["Governed doc", "docs", "index"]
		ports:           ["doc_store"]
		invariants:      ["inv_propagation", "inv_acyclic", "inv_unique_anchor", "inv_verdict_binding", "inv_all"]
	}
	git_peel: {
		title:           "Spike-Trunk Peel"
		doc:             "docs/guides/stacks.md"
		status:          "verified"
		qnt:             "models/git_peel/git_peel.qnt"
		schemas:         []
		implementations: ["py/tau/domain/git_peel.py"]
		terms:           []
		ports:           ["git"]
		invariants:      ["inv_trunk_preserved", "inv_containment", "inv_progress", "inv_fix", "inv_sync", "inv_fix_history", "inv_all"]
	}
	"0006": {
		title:           "Agent Mail"
		doc:             "docs/models/0006-agent-mail.md"
		status:          "prose-only"
		schemas:         []
		implementations: ["py/tau/domain/mail.py", "py/tau/domain/bus_wake.py"]
		terms:           ["Mailbox", "Inbox", "Message", "mail"]
		ports:           ["mail_store"]
		invariants:      []
	}
	"0007": {
		title:           "The Bus"
		doc:             "docs/models/0007-bus.md"
		status:          "prose-only"
		schemas:         []
		implementations: ["py/tau/domain/bus.py"]
		terms:           ["bus", "Topic", "Subscription", "Durable consumer", "At-most-once processing"]
		ports:           ["bus", "bus_server"]
		invariants:      []
	}
	"0008-usage": {
		title:           "Plan Usage Window Model"
		doc:             "docs/models/0008-usage.md"
		status:          "prose-only"
		schemas:         []
		implementations: ["py/tau/domain/usage.py"]
		terms:           ["usage", "Telemetry"]
		ports:           ["quota_source", "usage_store"]
		invariants:      []
	}
	"0008-waits": {
		title:      "Operational Waits"
		doc:        "docs/models/0008-waits.md"
		status:     "prose-only"
		schemas:    []
		terms:      ["Wake", "Lost wakeup", "Idle gate"]
		ports:      ["bus", "terminal"]
		invariants: []
	}
	"0009": {
		title:           "GitHub Sensor and Harness Hook"
		doc:             "docs/models/0009-github-sensor.md"
		status:          "prose-only"
		schemas:         ["schemas/github-sensor.cue"]
		implementations: ["py/tau/domain/harness_safety.py", "py/tau/domain/hook.py"]
		terms:           ["Harness hook", "Hook decision", "Trigger", "Trigger run"]
		ports:           ["forge", "harness", "bus"]
		invariants:      []
	}
	"0010": {
		title:      "Member Naming"
		doc:        "docs/models/0010-member-naming.md"
		status:     "prose-only"
		schemas:    []
		terms:      ["Member", "Identity", "Address"]
		ports:      []
		invariants: []
	}
	"0011": {
		title:       "Component Maturity and Spine Enforcement Gate"
		doc:         "docs/models/0011-maturity-and-spine-gate.md"
		status:      "verified"
		qnt:         "models/maturity_spine_gate/maturity_spine_gate.qnt"
		defects_qnt: "models/maturity_spine_gate/maturity_spine_gate_defects.qnt"
		schemas: [
			"schemas/maturity.cue",
			"schemas/policy_algebra.cue",
			"schemas/system_model_defs.cue",
			"schemas/system_model.cue",
		]
		implementations: [
			"py/tau/domain/cue_errors.py",
			"py/tau/domain/maturity.py",
			"py/tau/domain/spine_gate.py",
			"py/tau/domain/system_model.py",
			"py/tau/domain/test_durations.py",
		]
		terms: ["maturity", "spine", "gate", "Gate run"]
		ports: ["doc_store", "schema_engine"]
		invariants: [
			"inv_completeness",
			"inv_exact_level_soundness",
			"inv_confidence_monotonicity",
			"inv_max_one_draft_unit",
			"inv_deadlock_free",
			"inv_gate_b_runtime_spine",
			"inv_gate_b_no_stateful_exemption",
			"inv_gate_c_no_unquoted_deferral",
			"inv_gate_d_outbound_deny_filter",
			"inv_all",
		]
		parity: [
			{
				schema:     "schemas/maturity.cue"
				cue_def:    "#MaturityLevel"
				qnt_file:   "models/maturity_spine_gate/maturity_spine_gate.qnt"
				qnt_symbol: "LEVELS"
			},
		]
	}
	"0012": {
		title:           "Hosts as Desired State (TEP-8)"
		doc:             "docs/models/0012-hosts-as-desired-state.md"
		status:          "verified"
		qnt:             "models/hosts_desired_state/hosts_desired_state.qnt"
		defects_qnt:     "models/hosts_desired_state/hosts_desired_state_defects.qnt"
		schemas:         ["schemas/host-role.cue"]
		implementations: ["py/tau/domain/host.py"]
		terms:           ["Host", "host", "Overlay", "state"]
		ports:           ["git", "process"]
		invariants: [
			"inv_convergence_and_idempotency",
			"inv_role_conflict_and_guarantees",
			"inv_privilege_discipline",
			"inv_failure_classification_and_no_retry",
			"inv_event_first_unpushed_and_loud_push",
			"inv_completeness_551",
			"inv_all",
		]
	}
	"0013": {
		title:       "Live Dashboard"
		doc:         "docs/models/0013-live-dashboard.md"
		status:      "verified"
		qnt:         "models/live_dashboard/live_dashboard.qnt"
		defects_qnt: "models/live_dashboard/live_dashboard_defects.qnt"
		schemas:     ["schemas/dashboard.cue", "schemas/deck.cue"]
		implementations: [
			"ex/lib/tau/domain/dashboard.ex",
			"py/tau/domain/deck.py",
		]
		terms: ["deck", "Stack", "Question bundle", "Observer"]
		ports: ["bus"]
		invariants: [
			"inv_batch_validation_and_optional_edges",
			"inv_two_channel_non_destructive",
			"inv_atomic_answer_and_append_only_ledger",
			"inv_stack_as_unit_and_folding",
			"inv_completeness_551",
			"inv_card_policy_rules",
			"inv_all",
		]
	}
	"0014": {
		title:       "Self-Review Classifier Ladder and Declarative Classifier"
		doc:         "docs/models/0014-classifier-ladder.md"
		status:      "verified"
		qnt:         "models/classifier_ladder/classifier_ladder.qnt"
		defects_qnt: "models/classifier_ladder/classifier_ladder_defects.qnt"
		schemas:     ["schemas/classification.cue", "schemas/classification_telemetry.cue"]
		implementations: [
			"py/tau/domain/classification.py",
			"py/tau/domain/classification_telemetry.py",
			"py/tau/domain/ladder.py",
		]
		terms: ["classify", "ladder", "Abstain", "Calibration", "Classification verdict"]
		ports: ["classification_telemetry"]
		invariants: [
			"inv_abstention_and_fallback_soundness",
			"inv_calibration_gated_blocking",
			"inv_deterministic_first_ordering",
			"inv_content_hash_cache_soundness",
			"inv_pre_review_head_sha_and_no_false_pass",
			"inv_completeness_551",
			"inv_all",
		]
	}
	"0015": {
		title:       "Multimodal Parallel Classifier Ladder and Stage-Substance Gate"
		doc:         "docs/models/0015-multimodal-parallel-ladder.md"
		status:      "verified"
		qnt:         "models/multimodal_parallel_ladder/multimodal_parallel_ladder.qnt"
		defects_qnt: "models/multimodal_parallel_ladder/multimodal_parallel_ladder_defects.qnt"
		schemas:     ["schemas/classification.cue", "schemas/classification_telemetry.cue"]
		implementations: [
			"py/tau/domain/classification.py",
			"py/tau/domain/classification_telemetry.py",
			"py/tau/domain/ladder.py",
		]
		terms: ["classify", "classify_telemetry", "ladder", "Score", "Outcome"]
		ports: ["classification_telemetry"]
		invariants: [
			"inv_systemone_primitive_soundness",
			"inv_bundle_order_and_completeness",
			"inv_parallel_batch_and_routing",
			"inv_model_identity_fail_closed",
			"inv_advisory_vision_rung",
			"inv_stage_substance_gate",
			"inv_score_center_mad_soundness",
			"inv_telemetry_scope_isolation",
			"inv_outcome_join_and_promotion",
			"inv_all",
		]
		parity: [
			{
				schema:     "schemas/classification.cue"
				cue_def:    "#QuestionKind"
				qnt_file:   "models/multimodal_parallel_ladder/multimodal_parallel_ladder.qnt"
				qnt_symbol: "PRIMITIVES"
			},
		]
	}
	"0016": {
		title:       "Decision Graph Composition Algebra"
		doc:         "docs/models/0016-decision-graph.md"
		status:      "verified"
		qnt:         "models/decision_graph/algebra.qnt"
		defects_qnt: "models/decision_graph/algebra_defects.qnt"
		modules:     ["models/decision_graph/types.qnt"]
		schemas:     ["schemas/decision_graph.cue"]
		implementations: [
			"py/tau/domain/assurance_loop.py",
			"py/tau/domain/attack_lenses.py",
			"py/tau/domain/decision_graph.py",
		]
		itf_drivers: ["py/tests/test_decision_graph_itf_replay.py"]
		terms:       ["Decision graph", "Decision node", "Decision leaf", "Decision combinator", "Decision edge"]
		ports:       []
		invariants: [
			"inv_leaf_metadata",
			"inv_law1_order_invariance",
			"inv_law2_sequence_short_circuit",
			"inv_law3_fail_dominates_all",
			"inv_law4_all_abstain_never_passes",
			"inv_law5_monotonicity",
			"inv_law6_k_of_n_endpoints",
			"inv_law7_termination",
			"inv_law8_branch_static_targets",
			"inv_map_soundness",
			"inv_worked_examples",
			"inv_all",
		]
		parity: [
			{
				schema:     "schemas/decision_graph.cue"
				cue_def:    "#Verdict"
				qnt_file:   "models/decision_graph/types.qnt"
				qnt_symbol: "VERDICTS"
			},
		]
	}
	"0017": {
		title:       "Decision Graph Execution Semantics"
		doc:         "docs/models/0017-decision-graph-execution.md"
		status:      "verified"
		qnt:         "models/decision_graph/execution.qnt"
		defects_qnt: "models/decision_graph/execution_defects.qnt"
		modules:     ["models/decision_graph/types.qnt"]
		schemas:     ["schemas/decision_graph.cue"]
		implementations: [
			"py/tau/domain/decision_graph.py",
			"py/tau/domain/decision_graph_sim.py",
		]
		terms: ["Decision graph", "Trace", "Abstain"]
		ports: []
		invariants: [
			"inv_dag_acyclic",
			"inv_memoization_faithful",
			"inv_trace_sound",
			"inv_short_circuit_lazy",
			"inv_budget_safe",
			"inv_shadow_isolated",
			"inv_all",
		]
		parity: [
			{
				schema:     "schemas/decision_graph.cue"
				cue_def:    "#Verdict"
				qnt_file:   "models/decision_graph/types.qnt"
				qnt_symbol: "VERDICTS"
			},
		]
	}
	"0018": {
		title:           "Advanced Decision Graph Topologies"
		doc:             "docs/models/0018-decision-graph-topologies.md"
		status:          "verified"
		qnt:             "models/decision_graph/topologies.qnt"
		defects_qnt:     "models/decision_graph/topologies_defects.qnt"
		modules:         ["models/decision_graph/types.qnt"]
		schemas:         ["schemas/decision_graph.cue"]
		implementations: ["py/tau/domain/decision_graph_topologies_sim.py"]
		terms:           ["Decision graph", "Decision combinator", "Review"]
		ports:           []
		invariants: [
			"inv_asymmetric_deferral_safe",
			"inv_router_specialist_safe",
			"inv_confirm_before_escalate_faithful",
			"inv_pr_topk_aggregator_safe",
			"inv_all",
		]
		parity: [
			{
				schema:     "schemas/decision_graph.cue"
				cue_def:    "#Verdict"
				qnt_file:   "models/decision_graph/types.qnt"
				qnt_symbol: "VERDICTS"
			},
		]
	}
	"0019": {
		title:           "GitHub Rework Outcome Harvesting"
		doc:             "docs/models/0019-rework-outcome-harvesting.md"
		status:          "verified"
		qnt:             "models/rework_outcome_harvesting/rework_outcome_harvesting.qnt"
		defects_qnt:     "models/rework_outcome_harvesting/rework_outcome_harvesting_defects.qnt"
		schemas:         ["schemas/classification_telemetry.cue"]
		implementations: ["py/tau/domain/classification_telemetry.py"]
		terms:           ["Outcome", "outcome", "pr", "Review"]
		ports:           ["forge", "classification_telemetry"]
		invariants: [
			"inv_prefix_sha_binding",
			"inv_cosmetic_churn_excluded",
			"inv_right_censoring",
			"inv_causal_time_order",
			"inv_precedence_deterministic",
			"inv_no_cochanged_test_blame",
			"inv_all",
		]
		parity: [
			{
				schema:     "schemas/classification_telemetry.cue"
				cue_def:    "#ReworkProvenanceTier"
				qnt_file:   "models/rework_outcome_harvesting/rework_outcome_harvesting.qnt"
				qnt_symbol: "PROVENANCE_TIERS"
			},
		]
	}
	"0020": {
		title:       "PR Provenance and Durable PR Record Retention"
		doc:         "docs/models/0020-pr-provenance.md"
		status:      "simulated"
		qnt:         "models/pr_provenance/pr_provenance.qnt"
		defects_qnt: "models/pr_provenance/pr_provenance_defects.qnt"
		terms:       ["pr", "Review", "PR record"]
		ports:       ["forge"]
		invariants: [
			"inv_snapshot_complete_at_merge",
			"inv_approve_after_request_changes",
			"inv_fix_claim_cites_later_head",
			"inv_reviewed_heads_retained",
			"inv_all",
		]
	}
	"0021": {
		title:       "Capability Lifecycle and Fault Containment"
		doc:         "docs/models/0021-capability-lifecycle.md"
		status:      "simulated"
		qnt:         "models/capability_lifecycle/capability_lifecycle.qnt"
		defects_qnt: "models/capability_lifecycle/capability_lifecycle_defects.qnt"
		schemas:     []
		terms:       ["bus", "overlay", "pr", "release", "review", "session", "subscription"]
		ports:       ["bus", "forge", "git"]
		invariants: [
			"inv_no_build_without_triage",
			"inv_single_claimant",
			"inv_invoke_only_pinned_not_revoked",
			"inv_notify_monotonic_and_honest",
			"inv_all",
		]
		failure_modes: [
			{
				id:               "claimant_crash"
				fault:            "Builder crashes holding claim"
				defect_action:    "step_defect_claimant_crash"
				broken_invariant: "inv_single_claimant"
				routing_guard:    "Lease expiry + reclaim"
				mitigated_action: "step_mitigated_claimant_crash"
				progress_witness: "inv_progress_claimant_crash"
			},
			{
				id:               "duplicate_requests"
				fault:            "Two sessions submit overlapping requests"
				defect_action:    "step_defect_duplicate_requests"
				broken_invariant: "inv_notify_monotonic_and_honest"
				routing_guard:    "Triage cluster dedup + subscriber transfer"
				mitigated_action: "step_mitigated_duplicate_requests"
				progress_witness: "inv_progress_duplicate_requests"
			},
			{
				id:               "bus_loss_and_reorder"
				fault:            "Bus drops or reorders milestone notifications"
				defect_action:    "step_defect_bus_loss_and_reorder"
				broken_invariant: "inv_notify_monotonic_and_honest"
				routing_guard:    "Consumer monotonic high-water filter + canonical state query"
				mitigated_action: "step_mitigated_bus_loss_and_reorder"
				progress_witness: "inv_progress_bus_loss_and_reorder"
			},
			{
				id:               "review_rejection"
				fault:            "PR rejected at review or changes requested"
				defect_action:    "step_defect_review_rejection"
				broken_invariant: "inv_invoke_only_pinned_not_revoked"
				routing_guard:    "`closed_unmerged` terminal + rework loop gating `released`"
				mitigated_action: "step_mitigated_review_rejection"
				progress_witness: "inv_progress_review_rejection"
			},
			{
				id:               "overlay_pin_lag"
				fault:            "New capability released while overlay still on older pin"
				defect_action:    "step_defect_overlay_pin_lag"
				broken_invariant: "inv_invoke_only_pinned_not_revoked"
				routing_guard:    "Overlay pin check before invocation"
				mitigated_action: "step_mitigated_overlay_pin_lag"
				progress_witness: "inv_progress_overlay_pin_lag"
			},
			{
				id:               "revert_after_release"
				fault:            "Released capability reverted"
				defect_action:    "step_defect_revert_after_release"
				broken_invariant: "inv_invoke_only_pinned_not_revoked"
				routing_guard:    "`revoked` transition + subscriber notice + invoke exclusion"
				mitigated_action: "step_mitigated_revert_after_release"
				progress_witness: "inv_progress_revert_after_release"
			},
		]
	}
	"0022": {
		title:           "Stack Operations and Single-Stack Integrator Guard"
		doc:             "docs/models/0022-stack-operations.md"
		status:          "simulated"
		qnt:             "models/stack_operations/stack_operations.qnt"
		defects_qnt:     "models/stack_operations/stack_operations_defects.qnt"
		schemas:         ["schemas/decision_provenance.cue"]
		implementations: ["py/tau/domain/decision_scorecard.py", "py/tau/domain/pr_readiness.py", "py/tau/domain/prepush_gate.py", "py/tau/domain/stack.py"]
		terms:           ["pr", "stack"]
		ports:           ["forge", "git", "stack"]
		invariants: [
			"inv_single_active_stack",
			"inv_only_integrator_pushes_shared",
			"inv_no_push_after_downstack_merge",
			"inv_merge_point_sound",
			"inv_all",
		]
		failure_modes: [
			{
				id:               "parallel_main_pr"
				fault:            "Opening a second base=main PR without an exemption"
				defect_action:    "step_defect_parallel_main_pr"
				broken_invariant: "inv_single_active_stack"
				routing_guard:    "Single-stack guard requiring stacking onto active top or explicit exemption"
				mitigated_action: "step_mitigated_parallel_main_pr"
				progress_witness: "inv_progress_parallel_main_pr"
			},
			{
				id:               "builder_direct_push"
				fault:            "Builder pushes directly to a shared stack branch"
				defect_action:    "step_defect_builder_direct_push"
				broken_invariant: "inv_only_integrator_pushes_shared"
				routing_guard:    "Builder-local commits only; single integrator owns shared pushes"
				mitigated_action: "step_mitigated_builder_direct_push"
				progress_witness: "inv_progress_builder_direct_push"
			},
			{
				id:               "premature_push_after_merge"
				fault:            "Force-pushing upstack branch after downstack merge"
				defect_action:    "step_defect_premature_push_after_merge"
				broken_invariant: "inv_no_push_after_downstack_merge"
				routing_guard:    "Local-only sync after GitHub retargets upstack PR"
				mitigated_action: "step_mitigated_premature_push_after_merge"
				progress_witness: "inv_progress_premature_push_after_merge"
			},
			{
				id:               "stale_merge_point"
				fault:            "Selecting an upstack PR across an unapproved middle PR"
				defect_action:    "step_defect_stale_merge_point"
				broken_invariant: "inv_merge_point_sound"
				routing_guard:    "Full-downstack shippability check for merge-point selection"
				mitigated_action: "step_mitigated_stale_merge_point"
				progress_witness: "inv_progress_stale_merge_point"
			},
		]
	}
	"0023": {
		title:       "Three-Principal GitHub Authority & Auto-Merge Pointer"
		doc:         "docs/models/0023-principal-authority.md"
		status:      "simulated"
		qnt:         "models/principal_authority/principal_authority.qnt"
		defects_qnt: "models/principal_authority/principal_authority_defects.qnt"
		schemas: [
			"schemas/capability_ladder.cue",
			"schemas/security_model.cue",
			"schemas/system_model.cue",
			"schemas/system_model_defs.cue",
		]
		implementations: [
			"ex/lib/tau/domain/capability_seat.ex",
			"ex/lib/tau/domain/principal_authority.ex",
			"py/tau/domain/capability_ladder.py",
			"py/tau/domain/git_credential.py",
			"py/tau/domain/ruleset.py",
		]
		itf_drivers: []
		terms:       ["Trust boundary", "Principal", "Capability", "Auto-merge pointer"]
		ports:       []
		invariants: [
			"inv_human_sovereignty",
			"inv_auto_merge_pointer_base_only",
			"inv_no_premature_stack_merge",
			"inv_trust_boundary_isolation",
			"inv_separation_of_duties",
			"inv_review_visibility",
			"inv_all",
		]
		failure_modes: [
			{
				id:               "review_bot_approves"
				fault:            "Reviewer bot posts APPROVED review satisfying human approval slot"
				defect_action:    "step_defect_review_bot_approves"
				broken_invariant: "inv_human_sovereignty"
				routing_guard:    "Reviewer bot restricted to post_review_check; merge requires human_approved"
				mitigated_action: "step_mitigated_review_bot_approves"
				progress_witness: "inv_progress_human_sovereignty"
			},
			{
				id:               "arm_auto_merge_non_main"
				fault:            "Arming auto-merge on a stacked PR whose base != main"
				defect_action:    "step_defect_arm_auto_merge_non_main"
				broken_invariant: "inv_auto_merge_pointer_base_only"
				routing_guard:    "Auto-merge pointer guard requires base == main and at most one armed PR per repo"
				mitigated_action: "step_mitigated_arm_auto_merge_non_main"
				progress_witness: "inv_progress_auto_merge_pointer"
			},
			{
				id:               "cross_boundary_review"
				fault:            "Foreign principal in boundary_b posts a review on repo_a (boundary_a)"
				defect_action:    "step_defect_cross_boundary_review"
				broken_invariant: "inv_trust_boundary_isolation"
				routing_guard:    "Principal authority check requires principal_boundary(actor) == repo_boundary(repo)"
				mitigated_action: "step_mitigated_cross_boundary_review"
				progress_witness: "inv_progress_trust_boundary_isolation"
			},
			{
				id:               "check_run_only_review"
				fault:            "Reviewer bot posts check-run-only tau / review with no visible COMMENT PR review"
				defect_action:    "step_defect_check_run_only_review"
				broken_invariant: "inv_review_visibility"
				routing_guard:    "three_principal requires exact-head visible COMMENT PR review alongside tau / review Check Run"
				mitigated_action: "step_mitigated_check_run_only_review"
				progress_witness: "inv_progress_review_visibility"
			},
		]
	}
	"0024": {
		title:           "Formal Model of the GitHub Event Loop"
		doc:             "docs/models/0024-github-event-loop.md"
		status:          "simulated"
		qnt:             "models/github_event_loop/github_event_loop.qnt"
		schemas:         ["schemas/journal.cue"]
		implementations: ["ex/lib/tau/domain/github_event.ex", "ex/lib/tau/adapters/journal/outbox_relay.ex", "py/tau/domain/event_watch.py"]
		itf_drivers:     []
		terms:           ["journal", "Trust boundary", "Auto-merge pointer"]
		ports:           []
		invariants:      ["inv_idempotent_delivery", "inv_boundary_scoped_dispatch", "inv_pointer_advances_safely", "inv_all"]
	}
	"0025": {
		title:       "Outside-In Durable Resolver & Signal-Join Core"
		doc:         "docs/models/0025-durable-resolver.md"
		status:      "simulated"
		qnt:         "models/0025_durable_resolver/spec.qnt"
		defects_qnt: "models/0025_durable_resolver/spec_defects.qnt"
		schemas:     []
		implementations: [
			"py/tau/domain/durable_resolver.py",
			"py/tau/domain/compute_strategy.py",
		]
		itf_drivers: []
		terms:       ["journal", "at_most_once_processing", "control_plane"]
		ports:       ["recorder", "bus"]
		invariants: [
			"inv_bounded_recurrence",
			"inv_join_soundness",
			"inv_journal_before_resolved",
			"inv_lazy_demand_only",
			"inv_replay_idempotency",
			"inv_all",
		]
		failure_modes: [
			{
				id:               "unbounded_recurrence"
				fault:            "Rework loop fires after reaching MAX_RECURRENCE"
				defect_action:    "step_defect_unbounded_recurrence"
				broken_invariant: "inv_bounded_recurrence"
				routing_guard:    "Recurrence guard caps rework at MAX_RECURRENCE and fails cleanly when exhausted"
				mitigated_action: "step_mitigated_unbounded_recurrence"
				progress_witness: "inv_progress_bounded_recurrence"
			},
			{
				id:               "premature_join_fire"
				fault:            "Join promotes root to Ready before all dependencies are durably resolved"
				defect_action:    "step_defect_premature_join_fire"
				broken_invariant: "inv_join_soundness"
				routing_guard:    "Join predicate requires all_deps_resolved(nodes, journal, n)"
				mitigated_action: "step_mitigated_premature_join_fire"
				progress_witness: "inv_progress_join_soundness"
			},
			{
				id:               "ephemeral_resolve_without_journal"
				fault:            "Node marked Resolved without persisting durable signal to journal"
				defect_action:    "step_defect_ephemeral_resolve"
				broken_invariant: "inv_journal_before_resolved"
				routing_guard:    "Resolution appends durable journal entry before state commit"
				mitigated_action: "step_mitigated_ephemeral_resolve"
				progress_witness: "inv_progress_journal_before_resolved"
			},
			{
				id:               "lazy_unrequested_work"
				fault:            "Undemanded node activated in lazy mode"
				defect_action:    "step_defect_lazy_unrequested_work"
				broken_invariant: "inv_lazy_demand_only"
				routing_guard:    "Eager activation guarded by mode == eager"
				mitigated_action: "step_mitigated_lazy_unrequested_work"
				progress_witness: "inv_progress_lazy_demand_only"
			},
			{
				id:               "duplicate_replay_effect"
				fault:            "Replaying an already-journaled signal emits a duplicate side effect"
				defect_action:    "step_defect_duplicate_replay_effect"
				broken_invariant: "inv_replay_idempotency"
				routing_guard:    "Idempotent replay filter skips already-journaled signal keys"
				mitigated_action: "step_mitigated_duplicate_replay_effect"
				progress_witness: "inv_progress_replay_idempotency"
			},
		]
	}
	"0026": {
		title:       "Declarative PR Review Quorum Policy & Draft-PR Chronicle"
		adr:         "#772"
		status:      "simulated"
		qnt:         "models/review_quorum_policy/review_quorum_policy.qnt"
		defects_qnt: "models/review_quorum_policy/review_quorum_policy_defects.qnt"
		modules:     ["models/review_quorum_policy/review_lifecycle.qnt"]
		schemas: [
			"schemas/system_model_defs.cue",
			"schemas/system_model.cue",
			"schemas/verdict_record.cue",
		]
		implementations: [
			"py/tau/domain/review_policy.py",
			"py/tau/domain/verdict_record.py",
		]
		itf_drivers:        ["py/tests/test_review_quorum_policy_itf_replay.py"]
		conformance_bridge: "py/tests/test_review_policy_conformance.py"
		terms: [
			"Review group",
			"Review quorum",
			"Transition policy",
			"Fixup commit",
			"Open feedback",
		]
		ports: []
		invariants: [
			"inv_draft_never_merges",
			"inv_human_quorum_at_merge",
			"inv_bot_quorum_at_ready_and_merge",
			"inv_no_loose_threads_at_ready_or_merge",
			"inv_no_self_approval",
			"inv_reviewed_heads_retained",
			"inv_disjoint_quorum_slots",
			"inv_all",
		]
		failure_modes: [
			{
				id:               "two_tier1_bots_bypass_human_quorum"
				fault:            "Two tier-1 bots approve and attempt to merge without any tier-2 human approval"
				defect_action:    "step_defect_two_tier1_bots_bypass_human_quorum"
				broken_invariant: "inv_human_quorum_at_merge"
				routing_guard:    "Ready-to-Merge requires >= 1 current-head human_sovereign tier-2 approval disjoint from tier-1"
				mitigated_action: "step_mitigated_two_tier1_bots_bypass_human_quorum"
				progress_witness: "inv_progress_human_quorum_at_merge"
			},
			{
				id:               "two_tier2_humans_skip_tier1_quorum"
				fault:            "Two tier-2 humans approve and bypass the tier-1 bot review quorum"
				defect_action:    "step_defect_two_tier2_humans_skip_tier1_quorum"
				broken_invariant: "inv_bot_quorum_at_ready_and_merge"
				routing_guard:    "Draft-to-Ready and Ready-to-Merge both require >= 1 current-head tier-1 approval"
				mitigated_action: "step_mitigated_two_tier2_humans_skip_tier1_quorum"
				progress_witness: "inv_progress_bot_quorum_at_ready_and_merge"
			},
			{
				id:               "open_thread_escapes_to_ready"
				fault:            "PR advances from Draft to Ready while open review threads remain unresolved"
				defect_action:    "step_defect_open_thread_escapes_to_ready"
				broken_invariant: "inv_no_loose_threads_at_ready_or_merge"
				routing_guard:    "Draft-to-Ready policy requires open_threads == 0, unresolved_decisions == 0, zero active CHANGES_REQUESTED, and green CI"
				mitigated_action: "step_mitigated_open_thread_escapes_to_ready"
				progress_witness: "inv_progress_no_loose_threads_at_ready_or_merge"
			},
			{
				id:               "author_self_approves_slot"
				fault:            "PR author approves and credits itself toward a review quorum slot"
				defect_action:    "step_defect_author_self_approves_slot"
				broken_invariant: "inv_no_self_approval"
				routing_guard:    "Quorum evaluator and review actions exclude PR author from all review slots"
				mitigated_action: "step_mitigated_author_self_approves_slot"
				progress_witness: "inv_progress_no_self_approval"
			},
			{
				id:               "stale_approval_merges_after_fixup"
				fault:            "PR merges using a stale approval from an older head_id after a fixup commit"
				defect_action:    "step_defect_stale_approval_merges_after_fixup"
				broken_invariant: "inv_human_quorum_at_merge"
				routing_guard:    "Additive fixup commits advance head_id and invalidate prior-head approvals until re-approved on current head"
				mitigated_action: "step_mitigated_stale_approval_merges_after_fixup"
				progress_witness: "inv_progress_fresh_approval_after_fixup"
			},
			{
				id:               "overlapping_reviewer_double_counts"
				fault:            "A single reviewer belonging to two allow_overlap: false groups double-counts to satisfy both tier-2 and security slots"
				defect_action:    "step_defect_overlapping_reviewer_double_counts"
				broken_invariant: "inv_disjoint_quorum_slots"
				routing_guard:    "Exact bipartite disjoint slot matching requires distinct non-author approvers across allow_overlap: false groups"
				mitigated_action: "step_mitigated_overlapping_reviewer_double_counts"
				progress_witness: "inv_progress_disjoint_quorum_slots"
			},
		]
	}
	"0027": {
		title:       "Push-Release to Pull-Reconciled Fleet Rollout with Health-Gated Rollback"
		adr:         "#780"
		status:      "simulated"
		qnt:         "models/release_rollout/release_rollout.qnt"
		defects_qnt: "models/release_rollout/release_rollout_defects.qnt"
		schemas: [
			"schemas/system_model_defs.cue",
			"schemas/system_model.cue",
		]
		implementations:    ["py/tau/domain/release_rollout.py"]
		itf_drivers:        ["py/tests/test_release_rollout_itf_replay.py"]
		conformance_bridge: "py/tests/test_release_rollout.py"
		terms: [
			"Rollout stage",
			"Last known good",
			"Release quarantine",
			"Health-gated rollback",
			"Rollout target",
		]
		ports: []
		invariants: [
			"inv_stage_gate_respected",
			"inv_stable_channel_rejects_prerelease",
			"inv_attestation_required",
			"inv_failed_probe_restores_lkg",
			"inv_quarantined_release_no_thrash",
			"inv_monotonic_lkg",
			"all_invariants",
		]
		failure_modes: [
			{
				id:               "prerelease_advances_stable_target"
				fault:            "Stable-channel rollout target switches to a prerelease artifact"
				defect_action:    "step_defect_prerelease_advances_stable_target"
				broken_invariant: "inv_stable_channel_rejects_prerelease"
				routing_guard:    "Pull reconciler filters out prerelease artifacts for channel: stable targets"
				mitigated_action: "step_mitigated_prerelease_advances_stable_target"
				progress_witness: "inv_progress_prerelease_advances_stable_target"
			},
			{
				id:               "stage2_advances_before_stage1_healthy"
				fault:            "Stage-2 fleet host advances to a new release before Stage-1 control plane is healthy on that release"
				defect_action:    "step_defect_stage2_advances_before_stage1_healthy"
				broken_invariant: "inv_stage_gate_respected"
				routing_guard:    "Pull reconciler requires every prior stage to have committed LKG >= candidate version"
				mitigated_action: "step_mitigated_stage2_advances_before_stage1_healthy"
				progress_witness: "inv_progress_stage2_advances_before_stage1_healthy"
			},
			{
				id:               "unattested_artifact_deployed"
				fault:            "Target requiring attestation deploys an unattested release artifact"
				defect_action:    "step_defect_unattested_artifact_deployed"
				broken_invariant: "inv_attestation_required"
				routing_guard:    "Pull reconciler verifies artifact attestation before atomic switch when require_attestation is true"
				mitigated_action: "step_mitigated_unattested_artifact_deployed"
				progress_witness: "inv_progress_unattested_artifact_deployed"
			},
			{
				id:               "failed_probe_leaves_host_broken"
				fault:            "Failed post-switch health probe leaves target unhealthy on broken candidate instead of restoring LKG"
				defect_action:    "step_defect_failed_probe_leaves_host_broken"
				broken_invariant: "inv_failed_probe_restores_lkg"
				routing_guard:    "Health-gated rollback atomically restores active_version to lkg_version and marks target healthy"
				mitigated_action: "step_mitigated_failed_probe_leaves_host_broken"
				progress_witness: "inv_progress_failed_probe_restores_lkg"
			},
			{
				id:               "quarantined_release_thrash_retry"
				fault:            "Pull reconciler retries a failed release version that is already quarantined"
				defect_action:    "step_defect_quarantined_release_thrash_retry"
				broken_invariant: "inv_quarantined_release_no_thrash"
				routing_guard:    "Pull reconciler excludes all quarantined versions until a newer release is published"
				mitigated_action: "step_mitigated_quarantined_release_thrash_retry"
				progress_witness: "inv_progress_quarantined_release_no_thrash"
			},
			{
				id:               "silent_lkg_downgrade"
				fault:            "Target silently downgrades committed LKG below its highest previously committed version"
				defect_action:    "step_defect_silent_lkg_downgrade"
				broken_invariant: "inv_monotonic_lkg"
				routing_guard:    "Committed LKG advances strictly monotonically with SemVer and never regresses"
				mitigated_action: "step_mitigated_silent_lkg_downgrade"
				progress_witness: "inv_progress_monotonic_lkg"
			},
		]
	}
	"0028": {
		title:       "Event-Driven Fleet CI Reactor with Priority Failover"
		adr:         "#788"
		status:      "verified"
		qnt:         "models/fleet_ci_reactor/fleet_ci_reactor.qnt"
		defects_qnt: "models/fleet_ci_reactor/fleet_ci_reactor_defects.qnt"
		schemas:         ["schemas/system_model_defs.cue", "schemas/system_model.cue"]
		implementations: ["py/tau/domain/fleet_ci.py"]
		itf_drivers:     ["py/tests/test_fleet_ci_reactor_itf_replay.py"]
		terms: [
			"ci_worker_pool",
			"lease_epoch",
			"rerun_generation",
			"publish_intent",
			"failover_grace_window",
			"ci_worker_drain",
		]
		ports: ["forge", "recorder"]
		invariants: [
			"inv_dedup_single_initial_gen",
			"inv_priority_grace_respected",
			"inv_pause_drain_preserves_live_lease",
			"inv_stale_epoch_fenced",
			"inv_uncertain_create_reconciled",
			"inv_infra_exhaustion_never_passes",
			"inv_rerequest_pending_blocks_stale_green",
			"all_invariants",
		]
		failure_modes: [
			{
				id:               "duplicate_push_pr_creates_extra_gen"
				fault:            "Duplicate push and pull request delivery for the same job key creates a second initial generation"
				defect_action:    "step_defect_duplicate_push_pr_creates_extra_gen"
				broken_invariant: "inv_dedup_single_initial_gen"
				routing_guard:    "Both push and PR admission upsert generation 1 idempotently; only authenticated rerequests advance rerun_generation"
				mitigated_action: "step_mitigated_duplicate_push_pr_creates_extra_gen"
				progress_witness: "inv_progress_duplicate_push_pr_creates_extra_gen"
			},
			{
				id:               "tier2_steals_before_grace_window"
				fault:            "Tier-2 fallback worker claims a queued job before the failover grace window while Tier-1 is active and fresh"
				defect_action:    "step_defect_tier2_steals_before_grace_window"
				broken_invariant: "inv_priority_grace_respected"
				routing_guard:    "Lower-tier workers require higher-tier workers to be paused, draining, or stale, or server_clock >= queued_at + GRACE_WINDOW"
				mitigated_action: "step_mitigated_tier2_steals_before_grace_window"
				progress_witness: "inv_progress_tier2_steals_before_grace_window"
			},
			{
				id:               "pause_cancels_live_lease"
				fault:            "Pausing a busy Tier-1 worker abruptly cancels its active lease instead of draining to paused"
				defect_action:    "step_defect_pause_cancels_live_lease"
				broken_invariant: "inv_pause_drain_preserves_live_lease"
				routing_guard:    "Pause transitions active -> draining when a lease is live, excludes new grants immediately, and transitions to paused on completion or expiry"
				mitigated_action: "step_mitigated_pause_cancels_live_lease"
				progress_witness: "inv_progress_pause_cancels_live_lease"
			},
			{
				id:               "stale_epoch_overwrites_verdict"
				fault:            "Former lease holder submits after lease expiry and reclaim, overwriting the committed verdict"
				defect_action:    "step_defect_stale_epoch_overwrites_verdict"
				broken_invariant: "inv_stale_epoch_fenced"
				routing_guard:    "Verdict commits require matching owner, current generation, monotonic lease_epoch, and unexpired server-clock lease (409 otherwise)"
				mitigated_action: "step_mitigated_stale_epoch_overwrites_verdict"
				progress_witness: "inv_progress_stale_epoch_overwrites_verdict"
			},
			{
				id:               "uncertain_publish_duplicates_check_run"
				fault:            "Broker blindly retries an uncertain GitHub Check Run create without external_id reconciliation, producing duplicate runs"
				defect_action:    "step_defect_uncertain_publish_duplicates_check_run"
				broken_invariant: "inv_uncertain_create_reconciled"
				routing_guard:    "Broker correlates uncertain creates by external_id before retrying or publishing newer generations"
				mitigated_action: "step_mitigated_uncertain_publish_duplicates_check_run"
				progress_witness: "inv_progress_uncertain_publish_duplicates_check_run"
			},
			{
				id:               "infra_exhaustion_reports_success"
				fault:            "Exhausted infrastructure retry budget emits a false-green success verdict instead of terminal infra_error"
				defect_action:    "step_defect_infra_exhaustion_reports_success"
				broken_invariant: "inv_infra_exhaustion_never_passes"
				routing_guard:    "Infra retry exhaustion commits terminal infra_error with actionable summary and never produces a passing check"
				mitigated_action: "step_mitigated_infra_exhaustion_reports_success"
				progress_witness: "inv_progress_infra_exhaustion_reports_success"
			},
			{
				id:               "ready_for_review_creates_extra_gen"
				fault:            "PR ready_for_review transition on an already-verified commit SHA creates a redundant second full-CI generation"
				defect_action:    "step_defect_ready_for_review_creates_extra_gen"
				broken_invariant: "inv_dedup_single_initial_gen"
				routing_guard:    "PR admission admits opened/synchronize/reopened only; unchanged ready_for_review reuses verified generation 1 while ready-only guards run fresh"
				mitigated_action: "step_mitigated_ready_for_review_creates_extra_gen"
				progress_witness: "inv_progress_ready_for_review_creates_extra_gen"
			},
		]
	}
	"issue-labels": {
		title:           "GitHub Issue Label Catalog"
		doc:             "docs/specs/issue-labels.feature"
		status:          "verified"
		qnt:             "models/issue_labels/issue_labels.qnt"
		defects_qnt:     "models/issue_labels/issue_labels_defects.qnt"
		schemas:         ["schemas/issue-labels.cue"]
		implementations: ["py/tau/domain/issue_label.py", "py/tau/domain/issue_views.py"]
		itf_drivers:     ["py/tests/test_issue_labels_model_bdd.py"]
		terms:           ["GitHub issue label", "issue_label", "Label"]
		ports:           ["forge"]
		invariants: [
			"inv_read_only",
			"inv_guard",
			"inv_convergence",
			"inv_refusal",
		]
	}
	"journal": {
		title:       "Journal Capture, Checkpoint, and Outbox"
		doc:         "docs/specs/journal.feature"
		status:      "verified"
		qnt:         "models/journal/journal.qnt"
		defects_qnt: "models/journal/journal_defects.qnt"
		schemas:     ["schemas/journal.cue"]
		implementations: [
			"ex/lib/tau/domain/journal.ex",
			"py/tau/domain/journal.py",
			"py/tau/domain/journal_telemetry.py",
			"py/tau/domain/pr_provenance.py",
		]
		itf_drivers: [
			"ex/test/tau/contracts/journal_conformance_test.exs",
			"py/tests/test_journal_conformance.py",
		]
		terms: ["journal", "Message log", "Trace"]
		ports: ["recorder"]
		invariants: [
			"inv_idempotent_capture",
			"inv_checkpoint_monotonic",
			"inv_outbox_integrity",
			"inv_pinned_verdict_reproducible",
			"inv_visibility_isolation",
			"all_invariants",
		]
	}
}
