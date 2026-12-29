package schemas

// Negative conformance fixture (#788): fleet CI pools MUST enforce private-only visibility and reject fork PRs.
system_model: ci_worker_pools: "ci_pool.public_untrusted": {
	description:              "Invalid CI pool allowing public repository execution"
	trust_boundary:           "boundary.primary"
	ci_principal:             "principal.ci_app"
	repo_visibility:          "public"
	reject_fork_prs:          true
	failover_grace_seconds:   30
	heartbeat_stale_seconds:  45
	max_infra_retries:        2
	pending_rerequest_blocks: true
	workers: {
		"ci_worker.tier1_public": {
			description:    "Tier-1 worker"
			priority:       1
			trust_boundary: "boundary.primary"
			availability:   "active"
			capabilities:   ["darwin_arm64", "tau_ci"]
		}
	}
}
