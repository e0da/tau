// Production live dashboard configuration (#543, #581).
// Validated against schemas/dashboard.cue (#DashboardConfig).

card_kinds: [
	{
		kind:              "pr_review"
		intent:            "review"
		required_edges:    ["pr", "owner"]
		optional_edges:    ["ticket", "stack", "evidence"]
		required_evidence: ["ci_green"]
		max_above_fold:    3
	},
]
views: [
	{
		id:                   "default"
		title:                "Attention Deck"
		default_channel:      "my_order"
		fold_linked_entities: true
		concerns:             ["delivery"]
		max_above_fold:       3
	},
]
attention_budget: {
	slot_duration_minutes: 30
	concerns: [
		{
			concern:        "delivery"
			target_minutes: 60
			weight:         10
		},
	]
	rotation_order: ["delivery"]
}
card_policy: {
	forbidden_kinds: []
	policy_rules:    []
	required_evidence: {
		pr_review: ["ci_green"]
	}
}
