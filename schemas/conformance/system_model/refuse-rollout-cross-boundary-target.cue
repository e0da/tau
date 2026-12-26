package schemas

// Negative conformance fixture (#780): rollout targets MUST stay within their policy trust boundary.
system_model: rollout_policies: "rollout_policy.cross_boundary": {
	description:                 "Invalid rollout policy containing a cross-boundary target"
	trust_boundary:              "boundary.primary"
	require_monotonic_semver:    true
	auto_rollback_on_failure:    true
	quarantine_failed_release:   true
	require_prior_stage_healthy: true
	targets: {
		"target.cp_primary": {
			description:         "Stage-1 control plane in boundary.primary"
			kind:                "control_plane"
			stage:               1
			channel:             "stable"
			artifact_kind:       "container_image"
			trust_boundary:      "boundary.primary"
			require_attestation: true
			health_probe:        "http_ready_ok"
		}
		"target.external_fleet": {
			description:         "Stage-2 fleet host crossing into boundary.external_advisory"
			kind:                "fleet_host"
			stage:               2
			channel:             "stable"
			artifact_kind:       "cli_bundle"
			trust_boundary:      "boundary.external_advisory"
			require_attestation: true
			health_probe:        "cli_self_check_ok"
		}
	}
}
