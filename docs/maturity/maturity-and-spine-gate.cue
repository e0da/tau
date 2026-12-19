system: "maturity-and-spine-gate"
components: [
	{
		id:             "completeness"
		system:         "maturity-and-spine-gate"
		node_path:      "py/tau/domain/maturity.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "manifest"
		system:         "maturity-and-spine-gate"
		node_path:      "schemas/maturity.cue"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
		production_instances: [
			"docs/maturity/maturity-and-spine-gate.cue",
			"docs/maturity/classifier-ladder.cue",
			"docs/maturity/live-dashboard.cue",
			"docs/maturity/hosts-as-desired-state.cue",
		]
	},
	{
		id:             "report"
		system:         "maturity-and-spine-gate"
		node_path:      "py/tau/app/maturity/__init__.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "gate"
		system:         "maturity-and-spine-gate"
		node_path:      "py/tau/domain/pr_gate.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
]
