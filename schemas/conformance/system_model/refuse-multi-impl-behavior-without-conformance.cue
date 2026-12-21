package schemas

// Negative conformance fixture (#672): any #Behavior with len(implemented_by) > 1
// MUST declare both multi_impl_rationale and conformance_suite.
invalid_multi_impl_behavior: #SystemModel & {
	traits: {}
	archetypes: {}
	processes: {}
	backing_services: {}
	stores: {}
	surfaces: {}
	assumptions: {}
	trust_boundaries: {}
	principals: {}
	repo_authority_bindings: {}
	behaviors: {
		"behavior.duplicate_unguarded": {
			summary:        "Duplicated implementation without rationale or conformance suite"
			implemented_by: ["py/tau/domain/stack.py", "py/tau/domain/pr_gate.py"]
		}
	}
	claims: {}
}
