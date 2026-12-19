package schemas

// Declarative Decision Graph schema (e0da/tau#601).
// Enforces closed definitions for 3-valued K_3 verdicts, #598-grounded leaves,
// all 7 combinators, and statically declared branch targets.

#Verdict: "pass" | "fail" | "abstain"

#LeafKind: "system_one" | "deterministic" | "heuristic" | "human"

#ReducerKind: "all" | "any" | "k_of_n"

#CombinatorKind: "all" | "any" | "k_of_n" | "sequence" | "branch" | "map" | "fallback"

#NodeId: string & =~"^[a-z0-9][a-z0-9_-]*$"

#DecisionLeafSpec: close({
	id:              #NodeId
	kind:            #LeafKind
	description:     string & !=""
	min_confidence?: number & >=0 & <=1
	cost:            number & >=0 | *1.0
	task_ref?:       string & !=""
})

#DecisionCombinatorSpec: close({
	id:              #NodeId
	kind:            #CombinatorKind
	description?:    string
	children?:       [...#NodeId] & [_, ...]
	k?:              int & >=1
	reducer?:        #ReducerKind
	item_node?:      #NodeId
	declared_nodes?: [...#NodeId] & [_, ...]
	human_terminal?: #NodeId
})

#DecisionGraphSpec: close({
	name:        #NodeId
	description: string & !=""
	root:        #NodeId
	max_depth:   int & >=1 & <=16 | *4
	leaves:      [...#DecisionLeafSpec] & [_, ...]
	combinators: [...#DecisionCombinatorSpec]
})
