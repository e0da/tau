package schemas

// Live Dashboard and Attention Deck contracts (#543).
// All definitions are closed so unknown fields fail schema validation loudly.

#DeckChannel: "my_order" | "recommended"

#CardIntent: "triage" | "review" | "approve" | "draft-yes" | "resolve" | "acknowledge"

#EdgeKind: "ticket" | "pr" | "owner" | "stack" | "evidence"

#CardKindSpec: close({
	kind:              string & =~"^[a-z][a-z0-9_-]*$"
	intent:            #CardIntent
	required_edges:    [...#EdgeKind]
	optional_edges:    [...#EdgeKind]
	required_evidence: [...(string & !="")]
	max_above_fold:    int & >=1 & <=3
})

#ViewDefinition: close({
	id:                   string & =~"^[a-z][a-z0-9_-]*$"
	title:                string & !=""
	default_channel:      #DeckChannel | *"my_order"
	fold_linked_entities: bool | *true
	concerns:             [...(string & !="")]
	max_above_fold:       int & >=1 & <=3 | *3
})

#ConcernBudget: close({
	concern:        string & =~"^[a-z][a-z0-9_-]*$"
	target_minutes: int & >0
	weight:         int & >=0 | *10
})

#AttentionBudgetConfig: close({
	slot_duration_minutes: int & >0
	concerns:              [...#ConcernBudget] & [_, ...]
	rotation_order:        [...(string & !="")]
})

#PolicyRuleAction: "settle" | "refuse" | "require_draft_yes"

#CardPolicyRule: close({
	id:     string & =~"^[a-z][a-z0-9_-]*$"
	kind:   string & =~"^[a-z][a-z0-9_-]*$"
	action: #PolicyRuleAction
	reason: string & !=""
})

#CardPolicyConfig: close({
	forbidden_kinds: [...(string & =~"^[a-z][a-z0-9_-]*$")]
	policy_rules:    [...#CardPolicyRule]
	required_evidence: {
		[string & =~"^[a-z][a-z0-9_-]*$"]: [...(string & !="")]
	}
})

#DashboardConfig: close({
	card_kinds:       [...#CardKindSpec]
	views:            [...#ViewDefinition]
	attention_budget: #AttentionBudgetConfig
	card_policy:      #CardPolicyConfig
})
