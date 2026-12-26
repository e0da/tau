package schemas

// Negative conformance fixture (#772): ready_to_merge.quorums MUST include at least
// one quorum referencing a member_kind: "human_sovereign" review group.
system_model: review_policies: "review_policy.bot_only_merge": {
	description:    "Invalid merge policy without a human sovereign quorum"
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
				group:         "group.tier_1"
				min_approvals: 1
			},
		]
		stacked_merge_method:    "merge"
		standalone_merge_method: "squash"
	}
}
