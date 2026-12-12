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
	disposition: "classified" | "triage" | "denied" | "catalog_drift"
}

#IssueLabelFixture: {
	input:    #IssueLabelSnapshot
	expected: #IssueLabelResult
}

#LabelDeclaration: {
	name:        #IssueLabel
	color:       =~"^[0-9a-fA-F]{6}$"
	description: string & !=""
}

#LabelCatalogFixture: {
	observed: [...#LabelDeclaration]
	expected: [...#LabelDeclaration]
}

#IssueLabelDeclarations: [...#LabelDeclaration]
