package schemas

import "list"

// Canonical closed schemas for the tau Live Dashboard tracked-state records (e0da/tau#543).
// Shared across Python publishers (`tau dashboard publish`) and Elixir LiveView (`ex/`).
// Uses the same `#Visibility` type defined in `schemas/journal.cue`.

#DashboardKey: =~"^(decision|pr|bug)/[A-Za-z0-9._-]+$"

#DecisionRow: {
	label: string & !=""
	value: string & !=""
	url?:  (string & !="") | null
}

#DecisionAnswerKey: {
	key:   string & !=""
	label: string & !=""
}

#DecisionTier: "Sign" | "Judge" | "Push"

#DecisionData: {
	tier:           #DecisionTier
	headline:       string & !=""
	why:            string & !=""
	cost:           string & !=""
	status:         "open" | "resolved"
	rows:           [...#DecisionRow] & list.MaxItems(3)
	more?:          [...#DecisionRow]
	answer_keys:    [...#DecisionAnswerKey]
	weight?:        int
	weight_reason?: string | null
}

#DecisionRecord: {
	schema_version: "1"
	key:            =~"^decision/[A-Za-z0-9._-]+$"
	kind:           "decision"
	updated_at:     string & !=""
	source:         string & !=""
	visibility:     #Visibility
	deleted?:       bool
	data:           #DecisionData
}

#PrData: {
	repo:                string & !=""
	number:              int & >=1
	title:               string & !=""
	url:                 string & !=""
	state:               "open" | "closed" | "merged"
	draft:               bool
	stack_id?:           string & !=""
	stack_position?:     int & >=1
	is_merge_point?:     bool
	ci:                  "success" | "failure" | "pending" | "neutral" | "none" | "unknown"
	checks?:             [...string]
	review_decision:     "approved" | "changes_requested" | "review_required" | "none"
	mergeable?:          "mergeable" | "conflicting" | "unknown"
	unresolved_threads?: int & >=0
	author:              string & !=""
	owner?:              (string & !="") | null
	review_owed_by:      [...string]
	needs_look?:         bool
	needs_look_reason?:  string | null
	weight?:             int
	weight_reason?:      string | null
}

#PrRecord: {
	schema_version: "1"
	key:            =~"^pr/[A-Za-z0-9._-]+$"
	kind:           "pr"
	updated_at:     string & !=""
	source:         string & !=""
	visibility:     #Visibility
	deleted?:       bool
	data:           #PrData
}

#BugPriority: "Urgent" | "High" | "Medium" | "Low" | "No priority"
#BugSeverity: "critical" | "high" | "medium" | "low"

#BugData: {
	id:             string & !=""
	title:          string & !=""
	url:            string & !=""
	tracker?:       string & !=""
	priority?:      #BugPriority
	severity?:      #BugSeverity
	status:         "open" | "closed"
	state?:         string & !=""
	owner?:         (string & !="") | null
	weight?:        int
	weight_reason?: string | null
}

#BugRecord: {
	schema_version: "1"
	key:            =~"^bug/[A-Za-z0-9._-]+$"
	kind:           "bug"
	updated_at:     string & !=""
	source:         string & !=""
	visibility:     #Visibility
	deleted?:       bool
	data:           #BugData
}

#DashboardRecord: #DecisionRecord | #PrRecord | #BugRecord
