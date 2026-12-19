system: "classifier-ladder"
components: [
	{
		id:             "classification_schemas"
		system:         "classifier-ladder"
		node_path:      "schemas/classification.cue"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
		production_instances: [
			"config/classifiers/scope_hedging.cue",
			"config/classifiers/pr_file_review.cue",
			"config/classifiers/screenshot_caption.cue",
			"config/ladder/default.cue",
		]
	},
	{
		id:             "classification_domain"
		system:         "classifier-ladder"
		node_path:      "py/tau/domain/classification.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "ladder_domain"
		system:         "classifier-ladder"
		node_path:      "py/tau/domain/ladder.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "onejev_adapter"
		system:         "classifier-ladder"
		node_path:      "py/tau/adapters/classifier/onejev.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "content_hash_cache"
		system:         "classifier-ladder"
		node_path:      "py/tau/adapters/cache/content_hash_fs.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "ladder_app"
		system:         "classifier-ladder"
		node_path:      "py/tau/app/gate/ladder.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "ladder_cli"
		system:         "classifier-ladder"
		node_path:      "py/tau/entrypoints/cli.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "classification_telemetry_schema"
		system:         "classifier-ladder"
		node_path:      "schemas/classification_telemetry.cue"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
		production_instances: [
			"config/telemetry/default.cue",
		]
	},
	{
		id:             "classification_telemetry_domain"
		system:         "classifier-ladder"
		node_path:      "py/tau/domain/classification_telemetry.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "classification_telemetry_store"
		system:         "classifier-ladder"
		node_path:      "py/tau/adapters/classification_telemetry/classification_fs.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
	{
		id:             "classification_telemetry_app"
		system:         "classifier-ladder"
		node_path:      "py/tau/app/classify/telemetry.py"
		has_model:      true
		has_spec:       true
		has_tests:      true
		has_traces:     true
		mutation_score: 0
		ci_green_runs:  1
		evidence_fresh: true
	},
]
