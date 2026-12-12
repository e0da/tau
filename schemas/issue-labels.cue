package schemas

#IssueLabel: string & !=""

#IssueLabelSnapshot: {
	kind:       string & !=""
	labels:     [...#IssueLabel]
	catalog:    [...#IssueLabel]
	authorized: bool
}

#IssueLabelResult: {
	labels:      [...#IssueLabel]
	catalog:     [...#IssueLabel]
	disposition: "classified" | "triage" | "denied"
}

#IssueLabelFixture: {
	input:    #IssueLabelSnapshot
	expected: #IssueLabelResult
}
