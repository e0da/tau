package schemas

import "strings"

// Conceptual OOUX + Daniel Jackson Concept UI affordance model (Part of #638).
// Unification cross-checks guarantee that:
//   - every object relation targets a registered OOUX object
//   - every concept model_id binds to a registered model in schemas/models.cue
//   - every view slot binding references an attribute or relation on its bound object
//   - every view slot key is declared by its bound layout pattern
//   - every view affordance (concept, action) exists in the concepts registry

#PascalIdentifier: =~"^[A-Z][A-Za-z0-9]*$"

#UiObject: {
	description: string & !=""
	attributes: {[#Identifier]: string & !=""}
	relations: {[#Identifier]: or([for o, _ in ui.objects {o}])}
}

#Concept: {
	purpose: string & !=""
	state:   [...(string & !="")]
	actions: {[#Identifier]: string & !=""}
	model_id?: or([for m, _ in models {m}])
}

#LayoutSlot: {
	required: bool
	// Type-compatibility enforcement against attribute types is deferred to Peel 2.
	accepts: [...(string & !="")]
}

#LayoutPattern: {
	description: string & !=""
	slots: {[#Identifier]: #LayoutSlot}
}

#UiApp: {
	title:       string & !=""
	description: string & !=""
	base_route:  =~"^/"
}

#Affordance: {
	label:   string & !=""
	concept: or([for c, _ in ui.concepts {c}])
	action:  or([for a, _ in ui.concepts[concept].actions {a}])
}

#View: {
	app:         or([for a, _ in ui.apps {a}])
	_base_route: ui.apps[app].base_route
	route:       =~"^/"
	if _base_route != "/" {
		route: _base_route | strings.HasPrefix(_base_route + "/")
	}
	layout_pattern: or([for k, _ in ui.layout_patterns {k}])
	object:         or([for o, _ in ui.objects {o}])

	_valid_bindings: or([
		for attr, _ in ui.objects[object].attributes {attr},
		for rel, _ in ui.objects[object].relations {rel},
	])
	_valid_slots: or([for s, _ in ui.layout_patterns[layout_pattern].slots {s}])

	slot_bindings: {
		[string]: _valid_bindings
		for slot_name, slot in ui.layout_patterns[layout_pattern].slots if slot.required {
			(slot_name)!: _valid_bindings
		}
	}
	for slot_name, _ in slot_bindings {
		_check_slot: {
			(slot_name): slot_name & _valid_slots
		}
	}

	affordances: [...#Affordance]
}

#UiModel: {
	apps: {[#Identifier]: #UiApp}
	objects: {[#PascalIdentifier]: #UiObject}
	concepts: {[#Identifier]: #Concept}
	layout_patterns: {[#Identifier]: #LayoutPattern}
	views: {[#Identifier]: #View}
}

ui: #UiModel & {
	apps: {
		pr_provenance: {
			title:       "PR Provenance & Flow"
			description: "Track pull request snapshots, check runs, review rounds, and flow stage metrics."
			base_route:  "/pr-provenance"
		}
		assurance_telemetry: {
			title:       "Assurance Telemetry"
			description: "Inspect three-valued assurance verdicts, evidence leaves, calibration runs, and formal models."
			base_route:  "/assurance"
		}
		deck_triage: {
			title:       "Deck Triage"
			description: "Triage agent question cards, active lanes, and attention budgets."
			base_route:  "/deck"
		}
		journal: {
			title:       "Durable Journal"
			description: "Browse, filter, and stream live durable journal records from the outbox."
			base_route:  "/journal"
		}
		model_room: {
			title:       "Model Room"
			description: "Zoom across whole-system processes, backing services, stores, surfaces, assumptions, and GSN claims."
			base_route:  "/model"
		}
	}

	objects: {
		PullRequest: {
			description: "A GitHub pull request tracked through review and merge."
			attributes: {
				number:      "integer"
				title:       "string"
				branch:      "string"
				head_sha:    "string"
				merge_state: "string"
			}
			relations: {
				snapshots:     "PrSnapshot"
				check_runs:    "CheckRun"
				review_rounds: "ReviewRound"
				flow_metrics:  "FlowStageMetric"
			}
		}
		PrSnapshot: {
			description: "Point-in-time provenance capture of a pull request head commit."
			attributes: {
				snapshot_id: "string"
				head_sha:    "string"
				captured_at: "timestamp"
				diff_stat:   "string"
			}
			relations: {
				pull_request: "PullRequest"
				check_runs:   "CheckRun"
			}
		}
		CheckRun: {
			description: "CI or local verification check run bound to a commit SHA."
			attributes: {
				name:        "string"
				status:      "verdict"
				duration_ms: "integer"
				head_sha:    "string"
			}
			relations: {
				pull_request: "PullRequest"
				snapshot:     "PrSnapshot"
			}
		}
		ReviewRound: {
			description: "A single review pass against a pull request snapshot."
			attributes: {
				round_number: "integer"
				reviewer:     "string"
				decision:     "string"
				created_at:   "timestamp"
			}
			relations: {
				pull_request: "PullRequest"
				snapshot:     "PrSnapshot"
			}
		}
		FlowStageMetric: {
			description: "Aggregated cycle-time and queue metric for a PR flow stage."
			attributes: {
				stage_name: "string"
				p50_ms:     "integer"
				p95_ms:     "integer"
				wip_count:  "integer"
			}
			relations: {
				pull_request: "PullRequest"
			}
		}

		AssuranceVerdict: {
			description: "Three-valued assurance outcome (pass, fail, abstain) for a decision graph."
			attributes: {
				verdict_id:   "string"
				verdict:      "verdict"
				subject_ref:  "string"
				evaluated_at: "timestamp"
			}
			relations: {
				evidence_leaves: "EvidenceLeaf"
				formal_model:    "FormalModel"
			}
		}
		EvidenceLeaf: {
			description: "Atomic classifier or check leaf contributing to an assurance verdict."
			attributes: {
				leaf_id:    "string"
				verdict:    "verdict"
				confidence: "number"
				rationale:  "string"
			}
			relations: {
				assurance_verdict: "AssuranceVerdict"
				calibration_run:   "CalibrationRun"
			}
		}
		CalibrationRun: {
			description: "Calibration benchmark evaluating classifier precision and abstention."
			attributes: {
				run_id:        "string"
				model_version: "string"
				pass_rate:     "number"
				abstain_rate:  "number"
			}
			relations: {
				evidence_leaves: "EvidenceLeaf"
				formal_model:    "FormalModel"
			}
		}
		FormalModel: {
			description: "Registered Quint or prose formal model governing domain invariants."
			attributes: {
				model_id:        "string"
				title:           "string"
				status:          "string"
				invariant_count: "integer"
			}
			relations: {
				verdicts: "AssuranceVerdict"
			}
		}

		DeckCard: {
			description: "A single operator question or decision card in the triage deck."
			attributes: {
				card_id:  "string"
				prompt:   "string"
				priority: "string"
				state:    "string"
			}
			relations: {
				agent_lane:       "AgentLane"
				attention_budget: "AttentionBudget"
			}
		}
		AgentLane: {
			description: "An active agent execution lane emitting cards into the triage deck."
			attributes: {
				lane_id:    "string"
				role:       "string"
				status:     "string"
				updated_at: "timestamp"
			}
			relations: {
				cards:            "DeckCard"
				attention_budget: "AttentionBudget"
			}
		}
		AttentionBudget: {
			description: "Bounded operator attention allocation across active agent lanes."
			attributes: {
				budget_id:      "string"
				remaining_cost: "integer"
				window_label:   "string"
			}
			relations: {
				lanes: "AgentLane"
			}
		}

		JournalRecord: {
			description: "Immutable durable journal record streamed from the PostgreSQL outbox."
			attributes: {
				journal_seq: "integer"
				record_id:   "string"
				kind:        "string"
				subject_id:  "string"
				visibility:  "string"
				recorded_at: "timestamp"
			}
			relations: {}
		}

		SpineEntity: {
			description: "A process, backing service, store, or control surface in the whole-system model spine."
			attributes: {
				spine_id:      "string"
				category:      "string"
				role:          "string"
				scope:         "string"
				owner_process: "string"
			}
			relations: {
				claims:      "AssuranceClaim"
				assumptions: "SystemAssumption"
			}
		}
		AssuranceClaim: {
			description: "A GSN assurance claim linking required vs observed evidence and open defeaters."
			attributes: {
				claim_id:          "string"
				goal:              "string"
				property_class:    "string"
				required_evidence: "string"
				observed_evidence: "string"
			}
			relations: {
				subject:     "SpineEntity"
				assumptions: "SystemAssumption"
			}
		}
		SystemAssumption: {
			description: "An explicit architectural assumption monitored or verified across the system spine."
			attributes: {
				assumption_id: "string"
				statement:     "string"
				status:        "string"
				owner:         "string"
			}
			relations: {
				claims: "AssuranceClaim"
			}
		}
	}

	concepts: {
		provenance_capture: {
			purpose: "Bind pull request snapshots and review rounds to immutable commit SHAs."
			state: ["snapshots", "review_rounds", "check_runs"]
			actions: {
				refresh_snapshot: "Capture the latest head SHA and check runs for a pull request."
				inspect_round:    "Open the diff and check evidence for a specific review round."
			}
			model_id: "0019"
		}
		verdict_evaluation: {
			purpose: "Evaluate and inspect three-valued assurance verdicts and their evidence leaves."
			state: ["verdicts", "evidence_leaves"]
			actions: {
				inspect_trace: "Expand the decision graph trace and leaf rationales for a verdict."
				rerun_checks:  "Re-evaluate the decision graph against the current subject snapshot."
			}
			model_id: "0016"
		}
		calibration_audit: {
			purpose: "Track classifier calibration metrics and abstention behavior across runs."
			state: ["calibration_runs", "thresholds"]
			actions: {
				compare_runs: "Compare abstention and pass rates across two calibration runs."
			}
			model_id: "0014"
		}
		deck_dispatch: {
			purpose: "Answer, defer, or fold operator triage cards without losing ledger history."
			state: ["active_cards", "ledger", "attention_budget"]
			actions: {
				answer_card: "Record an operator answer on the append-only deck ledger."
				defer_card:  "Defer a card to the back of the triage queue."
				fold_stack:  "Fold related cards from the same lane into a single stack."
			}
			model_id: "0013"
		}
		journal_browsing: {
			purpose: "Filter, search, and live-stream durable journal records by kind, subject, and sequence."
			state: ["records", "filters", "selected_record"]
			actions: {
				filter_records: "Filter journal records by kind, subject_id, since_seq, or search query."
				clear_filters:  "Reset all active journal filters."
				inspect_record: "Inspect full metadata and payload for a selected journal record."
			}
		}
		model_room_zoom: {
			purpose: "Navigate between whole-system overview and focused spine entity detail with linked claims."
			state: ["zoom_level", "selected_spine_id", "category_filter"]
			actions: {
				zoom_overview: "Return to the whole-system overview of processes, services, stores, surfaces, assumptions, and claims."
				select_entity: "Zoom into a specific spine ID to inspect bindings, owners, assumptions, and linked claims."
			}
		}
	}

	layout_patterns: {
		index_detail: {
			description: "Master-detail index pairing a scannable list with a focused detail pane."
			slots: {
				heading:  {required: true, accepts: ["string", "integer"]}
				summary:  {required: true, accepts: ["string", "verdict"]}
				metadata: {required: false, accepts: ["string", "timestamp", "integer"]}
				related:  {required: false, accepts: ["relation"]}
			}
		}
		timeline_inspector: {
			description: "Chronological event or snapshot stream paired with an evidence inspector."
			slots: {
				heading:  {required: true, accepts: ["string", "timestamp"]}
				status:   {required: true, accepts: ["verdict", "string"]}
				timeline: {required: true, accepts: ["relation", "timestamp"]}
				detail:   {required: false, accepts: ["string", "relation"]}
			}
		}
		triage_queue: {
			description: "Prioritized operator queue with bounded attention context and quick actions."
			slots: {
				heading:  {required: true, accepts: ["string"]}
				priority: {required: true, accepts: ["string", "integer"]}
				context:  {required: false, accepts: ["relation", "string"]}
				budget:   {required: false, accepts: ["relation", "integer"]}
			}
		}
	}

	views: {
		pr_index: {
			app:       "pr_provenance"
			route:     "/pr-provenance"
			layout_pattern: "index_detail"
			object:    "PullRequest"
			slot_bindings: {
				heading:  "title"
				summary:  "merge_state"
				metadata: "head_sha"
				related:  "flow_metrics"
			}
			affordances: [
				{
					label:   "Refresh Snapshot"
					concept: "provenance_capture"
					action:  "refresh_snapshot"
				},
			]
		}
		pr_timeline: {
			app:       "pr_provenance"
			route:     "/pr-provenance/:number/timeline"
			layout_pattern: "timeline_inspector"
			object:    "PrSnapshot"
			slot_bindings: {
				heading:  "head_sha"
				status:   "diff_stat"
				timeline: "captured_at"
				detail:   "check_runs"
			}
			affordances: [
				{
					label:   "Inspect Review Round"
					concept: "provenance_capture"
					action:  "inspect_round"
				},
			]
		}
		assurance_verdicts: {
			app:       "assurance_telemetry"
			route:     "/assurance"
			layout_pattern: "index_detail"
			object:    "AssuranceVerdict"
			slot_bindings: {
				heading:  "subject_ref"
				summary:  "verdict"
				metadata: "evaluated_at"
				related:  "evidence_leaves"
			}
			affordances: [
				{
					label:   "Inspect Trace"
					concept: "verdict_evaluation"
					action:  "inspect_trace"
				},
				{
					label:   "Re-run Checks"
					concept: "verdict_evaluation"
					action:  "rerun_checks"
				},
			]
		}
		assurance_calibration: {
			app:       "assurance_telemetry"
			route:     "/assurance/calibration"
			layout_pattern: "timeline_inspector"
			object:    "CalibrationRun"
			slot_bindings: {
				heading:  "run_id"
				status:   "model_version"
				timeline: "evidence_leaves"
				detail:   "formal_model"
			}
			affordances: [
				{
					label:   "Compare Runs"
					concept: "calibration_audit"
					action:  "compare_runs"
				},
			]
		}
		deck_queue: {
			app:       "deck_triage"
			route:     "/deck"
			layout_pattern: "triage_queue"
			object:    "DeckCard"
			slot_bindings: {
				heading:  "prompt"
				priority: "priority"
				context:  "agent_lane"
				budget:   "attention_budget"
			}
			affordances: [
				{
					label:   "Answer Card"
					concept: "deck_dispatch"
					action:  "answer_card"
				},
				{
					label:   "Defer Card"
					concept: "deck_dispatch"
					action:  "defer_card"
				},
				{
					label:   "Fold Stack"
					concept: "deck_dispatch"
					action:  "fold_stack"
				},
			]
		}
		journal_stream: {
			app:            "journal"
			route:          "/journal"
			layout_pattern: "timeline_inspector"
			object:         "JournalRecord"
			slot_bindings: {
				heading:  "kind"
				status:   "visibility"
				timeline: "recorded_at"
				detail:   "subject_id"
			}
			affordances: [
				{
					label:   "Filter Records"
					concept: "journal_browsing"
					action:  "filter_records"
				},
				{
					label:   "Clear Filters"
					concept: "journal_browsing"
					action:  "clear_filters"
				},
				{
					label:   "Inspect Record"
					concept: "journal_browsing"
					action:  "inspect_record"
				},
			]
		}
		model_room: {
			app:            "model_room"
			route:          "/model"
			layout_pattern: "index_detail"
			object:         "SpineEntity"
			slot_bindings: {
				heading:  "spine_id"
				summary:  "category"
				metadata: "owner_process"
				related:  "claims"
			}
			affordances: [
				{
					label:   "Zoom Overview"
					concept: "model_room_zoom"
					action:  "zoom_overview"
				},
				{
					label:   "Select Spine Entity"
					concept: "model_room_zoom"
					action:  "select_entity"
				},
			]
		}
	}
}
