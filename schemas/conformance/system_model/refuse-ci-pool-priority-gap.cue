package schemas

// Negative conformance fixture (#788): CI worker priority tiers MUST be contiguous starting at 1.
system_model: ci_worker_pools: "ci_pool.priority_gap": {
	description:              "Invalid CI pool skipping priority tier 2 between tier 1 and tier 3"
	trust_boundary:           "boundary.primary"
	ci_principal:             "principal.ci_app"
	repo_visibility:          "private"
	reject_fork_prs:          true
	failover_grace_seconds:   30
	heartbeat_stale_seconds:  45
	max_infra_retries:        2
	pending_rerequest_blocks: true
	workers: {
		"ci_worker.tier1_ok": {
			description:    "Tier-1 worker"
			priority:       1
			trust_boundary: "boundary.primary"
			availability:   "active"
			capabilities:   ["darwin_arm64", "tau_ci"]
		}
		"ci_worker.tier3_gap": {
			description:    "Tier-3 worker with no Tier-2 worker"
			priority:       3
			trust_boundary: "boundary.primary"
			availability:   "active"
			capabilities:   ["darwin_arm64", "tau_ci"]
		}
	}
}
