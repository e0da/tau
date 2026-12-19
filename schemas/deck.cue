package schemas

// Closed canonical schemas for the tau decision deck, event ledger, and overlay policy (e0da/tau#543).

#CardState: "open" | "preparing" | "answered"

#CardAnswer: "y" | "n" | "edit"

#Card: close({
	id:           string & !=""
	kind:         string & !=""
	concern:      string & !=""
	ask:          string & !=""
	state:        #CardState
	blocked_on?:  string
	links?:       [...string]
	evidence?:    {[string]: _} | [...string]
	outbound?:    bool
	answer?:      #CardAnswer
	answered_at?: string & !=""
	answer_note?: string

	if outbound != _|_ && outbound == true {
		kind: "draft-yes"
	}
})

#LedgerEventType:
	"budget.set" |
	"slot.start" |
	"slot.end" |
	"slot.reconstructed" |
	"reconcile.proposed" |
	"reconcile.applied" |
	"card.sent" |
	"card.answered" |
	"policy.settled" |
	"card.refused"

#LedgerEvent: {
	type: #LedgerEventType
	at:   string & !=""
	...
}

#PolicyRule: close({
	name:          string & !=""
	kind?:         string & !=""
	concern?:      string & !=""
	ask_contains?: string & !=""
	action:        string & !=""
})

#DeckPolicy: close({
	forbidden_kinds?:   [...(string & !="")]
	policy_rules?:      [...#PolicyRule]
	required_evidence?: {[string]: [...(string & !="")]}
})
