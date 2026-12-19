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
		name:          "scope_hedging"
		task_path:     "config/classifiers/scope_hedging.cue"
		precision_bar: 0.95
		recall_bar:    0.95
		blocking:      false
		cache_scope:   "public"
	},
	{
		name:          "screenshot_caption"
		task_path:     "config/classifiers/screenshot_caption.cue"
		precision_bar: 0.95
		recall_bar:    0.95
		blocking:      false
		cache_scope:   "public"
	},
]
cache_scope: "public"
