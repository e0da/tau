// Production self-review classifier ladder configuration (#554, #581).
// Validated against schemas/classification.cue (#LadderConfig).

name: "default"
deterministic_rungs: [
	"ruff",
	"basedpyright",
	"lint-imports",
	"docs:check",
	"gitleaks",
]
classifier_rungs: [
	{
		name:      "scope_hedging"
		task_path: "config/classifiers/scope_hedging.cue"
		task: {
			name:        "scope_hedging"
			description: "Detect scope-hedging or half-measure phrasing in PR descriptions, plans, and commit messages (#550)."
			labels: [
				{
					name:        "hedged"
					description: "Text hedges scope with MVP, slice-1, placeholder, follow-up PR, or deferred-work framing."
				},
				{
					name:        "complete"
					description: "Text describes a complete, end-to-end implementation with full verification and no deferred half-measures."
				},
			]
			composition: {
				temperature:     1.0
				min_confidence:  0.75
				abstain_label:   "abstain"
				route_threshold: 0.85
			}
		}
		precision_bar: 0.95
		recall_bar:    0.95
		blocking:      false
		cache_scope:   "public"
	},
]
cache_scope: "public"
