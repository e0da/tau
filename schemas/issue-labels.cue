package schemas

#IssueLabel: string & !=""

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
