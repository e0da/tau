package schemas

// Negative conformance fixture (#788): CI workers MUST belong to the same trust boundary as their pool.
system_model: ci_worker_pools: "ci_pool.cross_boundary": {
	description:              "Invalid CI pool containing a worker in another trust boundary"
	trust_boundary:           "boundary.primary"
	ci_principal:             "principal.ci_app"
	repo_visibility:          "private"
	reject_fork_prs:          true
	failover_grace_seconds:   30
	heartbeat_stale_seconds:  45
	max_infra_retries:        2
	pending_rerequest_blocks: true
	workers: {
		"ci_worker.primary_ok": {
			description:    "Tier-1 worker in boundary.primary"
			priority:       1
			trust_boundary: "boundary.primary"
			availability:   "active"
			capabilities:   ["darwin_arm64", "tau_ci"]
		}
		"ci_worker.external_leak": {
			description:    "Tier-2 worker crossing into boundary.external_advisory"
			priority:       2
			trust_boundary: "boundary.external_advisory"
			availability:   "active"
			capabilities:   ["darwin_arm64", "tau_ci"]
		}
	}
}
