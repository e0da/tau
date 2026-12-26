package schemas

// Negative conformance fixture (#772): a github_app principal MUST NOT enter a
// human_sovereign review group.
system_model: review_groups: "group.bad_human_group": {
	description:    "Invalid human sovereign group containing a github_app principal"
	trust_boundary: "boundary.primary"
	member_kind:    "human_sovereign"
	members:        ["principal.reviewer_app"]
}
