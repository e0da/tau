package schemas

// Negative conformance fixture (#780): control_plane targets MUST run in stage 1.
system_model: rollout_policies: "rollout_policy.late_cp": {
	description:                 "Invalid rollout policy placing a control_plane target after stage 1"
	trust_boundary:              "boundary.primary"
	require_monotonic_semver:    true
	auto_rollback_on_failure:    true
	quarantine_failed_release:   true
	require_prior_stage_healthy: true
	targets: {
		"target.cp_stage1": {
			description:         "Valid stage-1 control plane target"
			kind:                "control_plane"
			stage:               1
			channel:             "stable"
			artifact_kind:       "container_image"
			trust_boundary:      "boundary.primary"
			require_attestation: true
			health_probe:        "http_ready_ok"
		}
		"target.cp_stage2": {
			description:         "Control plane erroneously placed in stage 2"
			kind:                "control_plane"
			stage:               2
			channel:             "stable"
			artifact_kind:       "container_image"
			trust_boundary:      "boundary.primary"
			require_attestation: true
			health_probe:        "http_ready_ok"
		}
	}
}
