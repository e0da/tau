package schemas

// Negative conformance fixture (#772): ready_to_merge.quorums MUST include at least
// one unconditional (no path_globs) human_sovereign quorum so non-matching PRs cannot
// bypass human sovereignty.
system_model: review_policies: "review_policy.conditional_human_only": {
	description:    "Invalid merge policy whose only human sovereign quorum is gated by path_globs"
	trust_boundary: "boundary.primary"
	draft_to_ready: {
		quorums: [
			{
				group:         "group.tier_1"
				min_approvals: 1
			},
		]
		require_ci_green:                true
		require_zero_unresolved_threads: true
		require_zero_changes_requested:  true
	}
	ready_to_merge: {
		require_draft_to_ready: true
		quorums: [
			{
				group:         "group.tier_2"
				min_approvals: 1
				path_globs:    ["schemas/**"]
			},
		]
		stacked_merge_method:    "merge"
		standalone_merge_method: "squash"
	}
}
