package schemas

// Declarative classifier (#507) and self-review classifier ladder (#554) schema.
// Enforces closed definitions, >=0.95 precision/recall calibration floor for
// blocking gate rules, and cache_scope partitioning.

#CacheScope: "public" | =~"^private:[a-z0-9][a-z0-9_-]*$" | "principal"

#QuestionKind: "noul" | "choice" | "score"

#NoulCriteria: close({
	true?:  string & !=""
	false?: string & !=""
})

#Label: close({
	name:        string & =~"^[a-z0-9][a-z0-9_-]*$"
	description: string & !=""
})

#CompositionConfig: close({
	temperature:     number & >0 | *1.0
	min_confidence:  number & >=0 & <=1 | *0.8
	abstain_label:   string & =~"^[a-z0-9][a-z0-9_-]*$" | *"abstain"
	route_threshold: number & >=0 & <=1 | *0.85
	fallback_model?: string & !=""
})

#EvalCase: close({
	id:             string & !=""
	input_text:     string & !=""
	expected_label: string & =~"^[a-z0-9][a-z0-9_-]*$"
	image?:         string & !=""
	notes?:         string
})

#TaskSpec: close({
	name:           string & =~"^[a-z0-9][a-z0-9_-]*$"
	description:    string & !=""
	kind:           #QuestionKind | *"choice"
	instructions?:  string & !=""
	labels?:        [...#Label] & [_, ...]
	noul_criteria?: #NoulCriteria
	score_levels?:  [...(string & !="")] & [_, ...]
	composition:    #CompositionConfig
	eval_cases?:    [...#EvalCase]
	rule_hash?:     string & !=""
})

#GateRuleSpec: close({
	name:            string & =~"^[a-z0-9][a-z0-9_-]*$"
	task:            #TaskSpec
	task_path?:      string & !=""
	precision_bar:   number & >=0.95 & <=1.0 | *0.95
	recall_bar:      number & >=0.95 & <=1.0 | *0.95
	blocking:        bool | *false
	cache_scope:     #CacheScope | *"public"
	expected_model?: string & !=""
})

#LadderConfig: close({
	name:                string & =~"^[a-z0-9][a-z0-9_-]*$"
	deterministic_rungs: [...(string & !="")] & [_, ...]
	classifier_rungs:    [...#GateRuleSpec]
	cache_scope:         #CacheScope | *"public"
	backend_url?:        string & !=""
	max_concurrency:     int & >=1 | *4
})

#TaskBundle: close({
	name:        string & =~"^[a-z0-9][a-z0-9_-]*$"
	description: string & !=""
	tasks:       [...#TaskSpec] & [_, ...]
})
