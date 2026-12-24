package schemas

// Declarative Decision Provenance & Scorecard schema (e0da/tau#730).
// Enforces closed definitions for span-level decision records and
// unresolved-decision PR readiness gates.

#DecisionStatus: "resolved" | "unresolved" | "waived"

#DecisionKind: "requirement" | "decision" | "inference" | "assumption"

#CodeSpan: close({
	path:        string & !="" & !~"^/" & !~"(^|/)\\.\\.(/|$)"
	start_line?: int & >=1
	end_line?:   int & >=1
	symbol?:     string & !=""
	if start_line != _|_ && end_line != _|_ {
		end_line: >=start_line
	}
})

#DecisionRecord: close({
	id:             string & !=""
	summary:        string & !=""
	kind:           #DecisionKind
	status:         #DecisionStatus
	spans:          [...#CodeSpan] & [_, ...]
	provenance?:    string & !=""
	waiver_reason?: string & !=""
	question?:      string & !=""
	context?:       string & !=""
	if status == "resolved" {
		provenance: string & !=""
	}
	if status == "waived" {
		waiver_reason: string & !=""
	}
})

#DecisionScorecard: close({
	version:   int & >=1
	decisions: [...#DecisionRecord]
})
