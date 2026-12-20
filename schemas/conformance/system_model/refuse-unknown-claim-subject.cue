package schemas

// Negative conformance fixture: every claim subject must resolve to a registered spine ID.
_invalid_claim_subject: #SystemModel & {
	processes: {
		"process.tau_cli": {
			workspace: "py"
			kind:      "invocation"
			bound_to:  ["py/tau/entrypoints/cli.py"]
		}
	}
	backing_services: {}
	stores: {}
	surfaces: {}
	assumptions: {}
	claims: {
		"claim.bad_subject": {
			goal:               "References an unregistered subject"
			property_class:     "safety"
			subjects:           ["process.nonexistent"]
			required_evidence:  "types"
			observed_evidence:  "types"
			conformance_bridge: "none"
			assumptions:        []
			open_defeaters:     []
		}
	}
}
