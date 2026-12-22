package schemas

// Minimal monotonic policy algebra kernel (#680).
// Traits carry optional CUE #constraint definitions, archetypes compose traits
// as order-free maps, and #Exemption provides a closed tagged-union for
// non-guaranteed trait exemptions.

#TraitId:     =~"^trait\\.[a-z][a-z0-9_]*$"
#ArchetypeId: =~"^archetype\\.[a-z][a-z0-9_]*$"
#SymbolRef:   =~"^(?:[a-z][a-z0-9_-]*:)?(?:py|ex|cue|qnt):[A-Za-z0-9_./:-]+$"

#ExemptionReasonKind:
	"structural_inapplicability" |
		"external_platform_mandate" |
		"intentional_tradeoff" |
		"staged_migration" |
		"migration_in_flight" |
		"analyzer_false_positive"

#Exemption: close({
	trait:         #TraitId
	reason:        "structural_inapplicability"
	justification: string & !=""
	owner:         "maintainer" | "agent"
}) | close({
	trait:         #TraitId
	reason:        "external_platform_mandate"
	justification: string & !=""
	owner:         "maintainer" | "agent"
	mandate_ref?:  string & !=""
}) | close({
	trait:         #TraitId
	reason:        "intentional_tradeoff"
	justification: string & !=""
	owner:         "maintainer"
}) | close({
	trait:           #TraitId
	reason:          "staged_migration"
	justification:   string & !=""
	owner:           "maintainer" | "agent"
	tracking_issue?: string & !=""
}) | close({
	trait:          #TraitId
	reason:         "migration_in_flight"
	justification:  string & =~"\\S"
	owner:          "maintainer" | "agent"
	tracking_issue: string & =~"\\S"
	sunset_trigger: string & =~"\\S"
}) | close({
	trait:         #TraitId
	reason:        "analyzer_false_positive"
	justification: string & !=""
	owner:         "maintainer" | "agent"
	symbol?:       #SymbolRef
})

#Trait: {
	guaranteed:  *false | bool
	description: string & !=""
	#constraint: {...}
}

#Archetype: {
	description: string & !=""
	traits:      {[#TraitId]: true}
}

#PolicySubject: {
	archetype?:    #ArchetypeId
	extra_traits?: {[#TraitId]: true}
	exemptions?:   [...#Exemption]
	...
}

// Exercise CLI wiring in process at the composition boundary. Spawn an
// executable when the process boundary itself is part of the contract.
