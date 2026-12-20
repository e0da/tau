// Coarse file-category router bundle for specialist DAG routing (#601).
// Validated against schemas/classification.cue (#TaskBundle).
// Routes each PR file patch to its specialist risk subgraph; conservative
// fallback evaluates the full risk checklist on ABSTAIN.

name:        "pr_file_router"
description: "Coarse 4-way file-category router (docs, tests, config_schema, core_code) for specialist risk DAGs (#601)."
tasks: [
	{
		name:         "file_category"
		description:  "Route a PR file patch to its coarse category (docs, tests, config_schema, or core_code) for specialist risk evaluation."
		kind:         "choice"
		instructions: "Classify this unified diff file patch into one coarse category so it can be routed to the appropriate specialist risk checklist."
		labels: [
			{
				name:        "docs"
				description: "Documentation, Markdown prose, ADRs, TEPs, glossaries, index files, or formal model specs without executable code or runtime config."
			},
			{
				name:        "tests"
				description: "Automated test suites, BDD specs, test helpers, or test fixtures."
			},
			{
				name:        "config_schema"
				description: "Declarative configuration, CUE schemas or classifier manifests, YAML/TOML/JSON, or build/tooling config."
			},
			{
				name:        "core_code"
				description: "Production source code including domain logic, application actions, IO adapters, or CLI entrypoints."
			},
		]
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
]
