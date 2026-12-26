package schemas

// Negative conformance fixture (#780): every rollout policy MUST include at least
// one stage 1 target with kind: "control_plane".
system_model: rollout_policies: "rollout_policy.missing_stage1_cp": {
	description:                 "Invalid rollout policy with no stage-1 control plane target"
	trust_boundary:              "boundary.primary"
	require_monotonic_semver:    true
	auto_rollback_on_failure:    true
	quarantine_failed_release:   true
	require_prior_stage_healthy: true
	targets: {
		"target.fleet_only": {
			description:         "Stage-2 fleet host without a stage-1 control plane"
			kind:                "fleet_host"
			stage:               2
			channel:             "stable"
			artifact_kind:       "cli_bundle"
			trust_boundary:      "boundary.primary"
			require_attestation: true
			health_probe:        "cli_self_check_ok"
		}
	}
}
