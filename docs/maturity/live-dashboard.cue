system: "live-dashboard"
components: [
	{
		id:             "dashboard_schemas"
		system:         "live-dashboard"
		node_path:      "schemas/dashboard.cue"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
		production_instances: [
			"config/dashboard/default.cue",
		]
	},
	{
		id:             "resolver_graph"
		system:         "live-dashboard"
		node_path:      "ex/lib/tau/app/dashboard.ex"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "deck_validator"
		system:         "live-dashboard"
		node_path:      "ex/lib/tau/domain/dashboard.ex"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "generic_resolvers"
		system:         "live-dashboard"
		node_path:      "ex/lib/tau/adapters/dashboard/generic_forge.ex"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "deck_channels"
		system:         "live-dashboard"
		node_path:      "ex/lib/tau/domain/dashboard.ex"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "attention_budget"
		system:         "live-dashboard"
		node_path:      "ex/lib/tau/domain/dashboard.ex"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "liveview_ui"
		system:         "live-dashboard"
		node_path:      "ex/lib/tau/entrypoints/dashboard_web/dashboard_live.ex"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "thin_cli"
		system:         "live-dashboard"
		node_path:      "ex/lib/tau/entrypoints/dashboard_web/api_controller.ex"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     false
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
]
