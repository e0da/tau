package schemas

// Negative conformance fixture (#788): CI pool principal MUST declare post_ci_check capability.
system_model: ci_worker_pools: "ci_pool.non_ci_principal": {
	description:              "Invalid CI pool binding release_app without post_ci_check capability"
	trust_boundary:           "boundary.primary"
	ci_principal:             "principal.release_app"
	repo_visibility:          "private"
	reject_fork_prs:          true
	failover_grace_seconds:   30
	heartbeat_stale_seconds:  45
	max_infra_retries:        2
	pending_rerequest_blocks: true
	workers: {
		"ci_worker.tier1_only": {
			description:    "Tier-1 worker in boundary.primary"
			priority:       1
			trust_boundary: "boundary.primary"
			availability:   "active"
			capabilities:   ["darwin_arm64", "tau_ci"]
		}
	}
}
