package schemas

// Negative conformance fixture (#772): every member of a review group MUST belong
// to the same trust_boundary as the review group itself.
system_model: review_groups: "group.cross_boundary": {
	description:    "Invalid primary-boundary review group containing an external advisory principal"
	trust_boundary: "boundary.primary"
	member_kind:    "github_app"
	members:        ["principal.external_advisory_agent"]
}
