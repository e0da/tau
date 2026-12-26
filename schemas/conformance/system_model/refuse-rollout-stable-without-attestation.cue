package schemas

// Negative conformance fixture (#780): channel: "stable" rollout targets MUST enforce
// require_attestation: true.
system_model: rollout_policies: "rollout_policy.unattested_stable": {
	description:                 "Invalid rollout policy with stable target disabling attestation"
	trust_boundary:              "boundary.primary"
	require_monotonic_semver:    true
	auto_rollback_on_failure:    true
	quarantine_failed_release:   true
	require_prior_stage_healthy: true
	targets: {
		"target.unattested_cp": {
			description:         "Stage-1 control plane on stable channel without attestation"
			kind:                "control_plane"
			stage:               1
			channel:             "stable"
			artifact_kind:       "container_image"
			trust_boundary:      "boundary.primary"
			require_attestation: false
			health_probe:        "http_ready_ok"
		}
	}
}
