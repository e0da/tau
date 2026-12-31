package schemas

// Federated whole-system Model Room spine & GSN Assurance Case Registry data (#648, #649, #680).
// Type definitions live in schemas/system_model_defs.cue and schemas/policy_algebra.cue.

system_model: #SystemModel & {
	traits: {
		"trait.no_wall_clock_sleep_in_unit": {
			guaranteed:  true
			description: "Reserve timed waits for integration and conformance tests. Scheduler yields do not wait on wall time."
		}
		"trait.no_raw_flag_interpolation": {
			guaranteed:  true
			description: "Use literal CLI option names and pass untrusted values as separate arguments."
		}
		"trait.fleet_owner_no_local_fs": {
			guaranteed:  true
			description: "Fleet-scoped owner stores must not be hosted on machine-local filesystem."
			#constraint: {
				hosted_by!: !="backing.local_fs"
				...
			}
		}
		"trait.host_vault_custody": {
			guaranteed:  true
			description: "Secret vaults holding control-plane keys must be hosted in backing.host_vault."
			#constraint: {
				hosted_by!: "backing.host_vault"
				...
			}
		}
	}

	archetypes: {
		"archetype.fleet_owner_store": {
			description: "Durable fleet-scoped owner store governed by tau_server."
			traits: {
				"trait.fleet_owner_no_local_fs": true
			}
		}
		"archetype.fleet_secret_vault": {
			description: "Control-plane secret vault store under host_vault custody."
			traits: {
				"trait.fleet_owner_no_local_fs": true
				"trait.host_vault_custody":      true
			}
		}
	}

	processes: {
		"process.tau_cli": {
			workspace: "py"
			kind:      "invocation"
			bound_to:  ["py/tau/entrypoints/cli.py", "py/tau/composition/actions.py"]
		}
		"process.tau_server": {
			workspace: "ex"
			kind:      "service"
			bound_to: [
				"ex/lib/tau/entrypoints/application.ex",
				"ex/lib/tau/entrypoints/journal/runtime.ex",
				"ex/lib/tau/entrypoints/journal/supervisor.ex",
			]
			supervised_children: [
				"Tau.Journal.Repo",
				"Bandit",
				"Tau.Entrypoints.Journal.Supervisor",
				"Tau.Composition.Dashboard",
			]
		}
		"process.chatgpt_export": {
			workspace: "py"
			kind:      "invocation"
			bound_to:  ["py/tau/entrypoints/chatgpt_export.py"]
		}
		"process.git_peel": {
			workspace: "py"
			kind:      "invocation"
			bound_to:  ["py/tau/entrypoints/git_peel.py"]
		}
		"process.nats_hub": {
			workspace: "external"
			kind:      "service"
			bound_to:  ["py/tau/adapters/bus_server/nats.py"]
		}
		"process.nats_leaf": {
			workspace: "external"
			kind:      "daemon"
			bound_to:  ["py/tau/adapters/bus/nats.py"]
		}
		"process.trigger_runner": {
			workspace: "py"
			kind:      "daemon"
			bound_to:  ["py/tau/app/bus/trigger.py"]
		}
	}

	backing_services: {
		"backing.postgres": {
			kind:        "relational_db"
			description: "Canonical durable PostgreSQL backing service for fleet-scoped state."
		}
		"backing.nats": {
			kind:        "message_bus"
			description: "NATS JetStream hub and leaf fabric for cross-host messaging and KV state."
		}
		"backing.github": {
			kind:        "forge_api"
			description: "GitHub API for pull requests, issues, reviews, labels, and check runs."
		}
		"backing.local_fs": {
			kind:        "filesystem"
			description: "Host-local filesystem permitted only for process/machine caches, outboxes, and local logs."
		}
		"backing.host_vault": {
			kind:        "secret_vault"
			description: "Control-plane secret vault hosted exclusively on process.tau_server for GitHub App private keys."
		}
	}

	stores: {
		"store.journal_records": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["ex/lib/tau/adapters/journal/postgres_repo.ex", "ex/priv/repo/migrations"]
			intent_owner:  "maintainer"
		}
		"store.pr_records": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/gh_pr.py", "py/tau/domain/pr.py", "py/tau/domain/pr_provenance.py", "py/tau/app/pr/provenance.py"]
			intent_owner:  "maintainer"
		}
		"store.deck_state": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/deck_journal.py", "py/tau/app/deck/__init__.py"]
			intent_owner:  "maintainer"
		}
		"store.classification_telemetry": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/classification_telemetry/journal.py"]
			intent_owner:  "maintainer"
		}
		"store.gate_ladder": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/app/gate/ladder.py", "py/tau/domain/ladder.py"]
			intent_owner:  "maintainer"
		}
		"store.usage_metrics": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/usage_store/journal.py"]
			intent_owner:  "maintainer"
		}
		"store.ci_telemetry": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/app/ci/telemetry.py", "py/tau/adapters/gh_telemetry.py"]
			intent_owner:  "maintainer"
		}
		"store.agent_mail": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/mail_journal.py"]
			intent_owner:  "maintainer"
		}
		"store.local_outbox": {
			role:          "outbox"
			scope:         "machine"
			hosted_by:     "backing.local_fs"
			owner_process: "process.tau_cli"
			bound_to:      ["py/tau/adapters/telemetry.py", "py/tau/adapters/journal_outbox.py"]
			intent_owner:  "maintainer"
		}
		"store.hook_decisions_local_log": {
			role:          "cache"
			scope:         "machine"
			hosted_by:     "backing.local_fs"
			owner_process: "process.tau_cli"
			bound_to:      ["py/tau/adapters/mail_claude.py", "py/tau/adapters/mail_antigravity.py"]
			intent_owner:  "maintainer"
		}
		"store.github_app_vault": {
			archetype:     "archetype.fleet_secret_vault"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.host_vault"
			owner_process: "process.tau_server"
			bound_to:      ["ex/lib/tau/adapters/github_app/vault.ex"]
			intent_owner:  "maintainer"
		}
		"store.rollout_state": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/rollout_journal.py", "py/tau/app/rollout/__init__.py"]
			intent_owner:  "maintainer"
		}
		"store.ci_reactor_state": {
			archetype:     "archetype.fleet_owner_store"
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["models/fleet_ci_reactor/fleet_ci_reactor.qnt"]
			intent_owner:  "maintainer"
		}
	}

	transitional_store_adapters: {
		"adapter.durable_resolver_jsonl": {
			path:           "py/tau/adapters/durable_resolver_jsonl.py"
			reason_kind:    "migration_in_flight"
			tracking_issue: "#675"
			sunset_trigger: "Swap JsonlResolverJournal to central PostgreSQL/NATS control-plane adapter and retire local JSONL file locking."
		}
		"adapter.capability_seat_jsonl": {
			path:           "py/tau/adapters/capability_seat_jsonl.py"
			reason_kind:    "migration_in_flight"
			tracking_issue: "#667"
			sunset_trigger: "Swap JsonlSeatPoolStore to central PostgreSQL/NATS seat pool adapter and retire local JSONL file locking."
		}
		"adapter.assurance_ledger_jsonl": {
			path:           "py/tau/adapters/assurance_ledger_jsonl.py"
			store:          "store.gate_ladder"
			reason_kind:    "migration_in_flight"
			tracking_issue: "#633"
			sunset_trigger: "Swap JsonlAssuranceLedger to central PostgreSQL/NATS assurance ledger adapter and retire local JSONL file locking."
		}
		"adapter.usage_store_jsonl": {
			path:           "py/tau/adapters/usage_store/jsonl.py"
			store:          "store.usage_metrics"
			reason_kind:    "migration_in_flight"
			tracking_issue: "#368"
			sunset_trigger: "Retire JsonlUsageStore once all usage persistence and conformance suites run exclusively against store.usage_metrics in PostgreSQL."
		}
		"adapter.classification_telemetry_fs": {
			path:           "py/tau/adapters/classification_telemetry/fs.py"
			store:          "store.classification_telemetry"
			reason_kind:    "migration_in_flight"
			tracking_issue: "#715"
			sunset_trigger: "Retire FsClassificationTelemetryStore once all classification telemetry writes and tests run exclusively against store.classification_telemetry in PostgreSQL."
		}
		"adapter.deck_fs": {
			path:           "py/tau/adapters/deck_fs.py"
			store:          "store.deck_state"
			reason_kind:    "migration_in_flight"
			tracking_issue: "#715"
			sunset_trigger: "Retire DeckFsStore once all deck state and ledger persistence runs exclusively against store.deck_state in PostgreSQL."
		}
	}

	surfaces: {
		"surface.cli": {
			kind:     "cli"
			bound_to: ["py/tau/entrypoints/cli.py"]
		}
		"surface.dashboard_web": {
			kind:     "web"
			bound_to: ["ex/lib/tau/composition/dashboard.ex", "ex/lib/tau/domain/dashboard.ex"]
		}
		"surface.journal_http": {
			kind:     "http"
			bound_to: ["ex/lib/tau/entrypoints/journal/router.ex"]
		}
		"surface.harness_hooks": {
			kind:     "harness_hook"
			bound_to: ["py/tau/app/harness_hook/__init__.py"]
		}
		"surface.git_hooks": {
			kind:     "git_hook"
			bound_to: ["py/tau/adapters/git_hook.py"]
		}
	}

	assumptions: {
		"assumption.postgres_rls_enforced": {
			statement:    "PostgreSQL enforces row-level security policies for every non-superuser connection."
			monitored_by: "ex/test/tau/contracts/journal_conformance_test.exs"
			status:       "verified"
			owner:        "maintainer"
		}
		"assumption.github_linear_stack_retarget": {
			statement:    "GitHub native stacks automatically retarget upstack PRs after a downstack PR merges."
			monitored_by: "models/stack_operations/stack_operations.qnt"
			status:       "monitored"
			owner:        "maintainer"
		}
		"assumption.cue_single_source_of_truth": {
			statement:    "All runtime schemas and architecture registries are vetted by CUE in CI before merge."
			monitored_by: "mise run check"
			status:       "verified"
			owner:        "maintainer"
		}
		"assumption.calibration_labels_unbiased": {
			statement:    "Harvested ground-truth rework labels reflect true defect rates without systematic censoring bias."
			monitored_by: "models/rework_outcome_harvesting/rework_outcome_harvesting.qnt"
			status:       "unverified"
			owner:        "maintainer"
		}
	}

	trust_boundaries: {
		"boundary.primary": {
			description:       "Primary three-principal GitHub authority boundary for managed repositories."
			allowed_harnesses: ["claude", "codex", "antigravity"]
			authority_profile: "three_principal"
		}
		"boundary.external_advisory": {
			description:       "External read-only advisory boundary with zero cross-boundary GitHub write authority."
			allowed_harnesses: ["claude", "codex"]
			authority_profile: "advisory"
		}
	}

	principals: {
		"principal.human_sovereign": {
			kind:           "human_sovereign"
			trust_boundary: "boundary.primary"
			capabilities:   ["open_pr", "push_branch", "approve_pr", "arm_auto_merge", "cut_release_tag", "bypass_protect_main", "read_repo"]
			description:    "Human maintainer holding sole PR approval and branch-protection bypass sovereignty."
		}
		"principal.integrator_app": {
			kind:           "github_app"
			trust_boundary: "boundary.primary"
			capabilities:   ["open_pr", "push_branch", "arm_auto_merge", "read_repo"]
			description:    "Integrator GitHub App authoring branches, opening PRs, and arming the base=main auto-merge pointer."
		}
		"principal.reviewer_app": {
			kind:           "github_app"
			trust_boundary: "boundary.primary"
			capabilities:   ["post_pr_review", "post_review_check", "read_repo"]
			description:    "Reviewer GitHub App posting PR reviews and required review check runs without human approval authority."
		}
		"principal.release_app": {
			kind:           "github_app"
			trust_boundary: "boundary.primary"
			capabilities:   ["cut_release_tag", "read_repo"]
			description:    "Release GitHub App cutting signed release tags and artifacts."
		}
		"principal.ci_app": {
			kind:           "github_app"
			trust_boundary: "boundary.primary"
			capabilities:   ["post_ci_check", "read_repo"]
			description:    "Dedicated fleet CI GitHub App publishing Check Runs for private repositories, distinct from integrator and review principals (#788)."
		}
		"principal.external_advisory_agent": {
			kind:           "github_app"
			trust_boundary: "boundary.external_advisory"
			capabilities:   ["read_repo"]
			description:    "External advisory principal restricted to read-only access within its own trust boundary."
		}
	}

	repo_authority_bindings: {
		"repo_binding.primary_managed": {
			trust_boundary:     "boundary.primary"
			author_principal:   "principal.integrator_app"
			review_principal:   "principal.reviewer_app"
			approver_principal: "principal.human_sovereign"
			authority_profile:  "three_principal"
		}
		"repo_binding.external_advisory": {
			trust_boundary:    "boundary.external_advisory"
			authority_profile: "advisory"
		}
	}

	review_groups: {
		"group.tier_1": {
			description:    "Automated tier-1 review group performing Draft-to-Ready PR reviews and check runs."
			trust_boundary: "boundary.primary"
			member_kind:    "github_app"
			members:        ["principal.reviewer_app"]
		}
		"group.tier_2": {
			description:    "Human sovereign tier-2 approval group holding Ready-to-Merge sovereignty."
			trust_boundary: "boundary.primary"
			member_kind:    "human_sovereign"
			members:        ["principal.human_sovereign"]
		}
	}

	review_policies: {
		"review_policy.default_managed": {
			description:    "Default two-tier PR review quorum policy for managed repositories (#772)."
			trust_boundary: "boundary.primary"
			draft_to_ready: {
				quorums: [
					{
						group:         "group.tier_1"
						min_approvals: 1
					},
				]
				require_ci_green:                  true
				require_zero_unresolved_threads:   true
				require_zero_changes_requested:    true
				require_zero_unresolved_decisions: true
			}
			ready_to_merge: {
				require_draft_to_ready: true
				quorums: [
					{
						group:         "group.tier_2"
						min_approvals: 1
					},
				]
				stacked_merge_method:    "merge"
				standalone_merge_method: "squash"
			}
		}
	}

	rollout_policies: {
		"rollout_policy.default_managed": {
			description:                 "Default staged push-release to pull-reconciled fleet rollout policy (#780)."
			trust_boundary:              "boundary.primary"
			require_monotonic_semver:    true
			auto_rollback_on_failure:    true
			quarantine_failed_release:   true
			require_prior_stage_healthy: true
			targets: {
				"target.control_plane_journal": {
					description:         "Stage-1 control-plane service hosting the fleet journal and rollout state store."
					kind:                "control_plane"
					stage:               1
					channel:             "stable"
					artifact_kind:       "container_image"
					trust_boundary:      "boundary.primary"
					require_attestation: true
					health_probe:        "http_ready_and_journal_migrations_ok"
				}
				"target.fleet_workstation_cli": {
					description:         "Stage-2 fleet workstation CLI bundle reconciled after stage-1 control plane is healthy."
					kind:                "fleet_host"
					stage:               2
					channel:             "stable"
					artifact_kind:       "cli_bundle"
					trust_boundary:      "boundary.primary"
					require_attestation: true
					health_probe:        "cli_self_check_and_control_plane_ping_ok"
				}
				"target.downstream_overlay_pin": {
					description:         "Stage-3 downstream overlay pin PR reconciled after stage-2 fleet hosts are healthy."
					kind:                "overlay_pin"
					stage:               3
					channel:             "stable"
					artifact_kind:       "overlay_pin_pr"
					trust_boundary:      "boundary.primary"
					require_attestation: true
					health_probe:        "overlay_ci_and_smoke_probe_ok"
				}
			}
		}
	}

	ci_worker_pools: {
		"ci_pool.primary_private": {
			description:              "Priority-tiered private-repository fleet CI worker pool (#788)."
			trust_boundary:           "boundary.primary"
			ci_principal:             "principal.ci_app"
			repo_visibility:          "private"
			reject_fork_prs:          true
			failover_grace_seconds:   30
			heartbeat_stale_seconds:  45
			max_infra_retries:        2
			pending_rerequest_blocks: true
			workers: {
				"ci_worker.tier1_primary": {
					description:    "Preferred Tier-1 workstation CI worker with manual pause and active-lease drain support."
					priority:       1
					trust_boundary: "boundary.primary"
					availability:   "active"
					capabilities:   ["darwin_arm64", "isolated_checkout", "tau_ci"]
					pause_policy: {
						manual_allowed:     true
						allowed_reasons:    ["manual", "battery_low", "cpu_high", "maintenance"]
						drain_active_lease: true
					}
				}
				"ci_worker.tier2_fallback": {
					description:    "Always-on Tier-2 fleet CI worker providing priority failover when Tier-1 is paused, draining, or stale."
					priority:       2
					trust_boundary: "boundary.primary"
					availability:   "active"
					capabilities:   ["darwin_arm64", "isolated_checkout", "tau_ci"]
					pause_policy: {
						manual_allowed:     true
						allowed_reasons:    ["manual", "maintenance"]
						drain_active_lease: true
					}
				}
			}
		}
	}

	behaviors: {
		"behavior.reflexion_drift_check": {
			summary:        "Compute Reflexion convergences, divergences, absences, and claim audits against the system model."
			inputs:         ["SystemModel", "ExtractedFact"]
			outputs:        ["DriftReport"]
			surfaces:       ["surface.cli"]
			implemented_by: ["py/tau/domain/system_model.py"]
			claims:         ["claim.single_owner_placement"]
		}
		"behavior.single_active_stack_guard": {
			summary:        "Enforce that at most one active PR stack targets main at a time unless exempted."
			inputs:         ["open_prs", "exemptions"]
			outputs:        ["stack_guard_decision"]
			surfaces:       ["surface.cli"]
			implemented_by: ["py/tau/domain/stack.py"]
			claims:         ["claim.single_active_stack"]
		}
		"behavior.pr_gate_evaluation": {
			summary:        "Evaluate PR merge readiness, review checks, and human sovereignty requirements before merge."
			inputs:         ["pull_request_state", "review_checks"]
			outputs:        ["merge_gate_verdict"]
			surfaces:       ["surface.cli"]
			implemented_by: ["py/tau/domain/pr_gate.py"]
			claims:         ["claim.three_principal_sovereignty"]
		}
		"behavior.journal_outbox_delivery": {
			summary:              "Append journal records durably via local outbox and Elixir Postgres repo without silent drop."
			inputs:               ["journal_record"]
			outputs:              ["persisted_journal_entry"]
			surfaces:             ["surface.journal_http", "surface.cli"]
			implemented_by:       ["py/tau/adapters/journal_outbox.py", "ex/lib/tau/adapters/journal/postgres.ex"]
			multi_impl_rationale: "CLI clients stage offline writes in a local machine outbox while tau_server owns canonical PostgreSQL ingestion."
			conformance_suite:    "ex/test/tau/contracts/journal_conformance_test.exs"
			claims:               ["claim.journal_outbox_once"]
		}
		"behavior.dashboard_projection": {
			summary:        "Project live fleet journal and control-plane state to the web dashboard."
			inputs:         ["journal_records", "visibility_scope"]
			outputs:        ["dashboard_view"]
			surfaces:       ["surface.dashboard_web"]
			implemented_by: ["ex/lib/tau/domain/dashboard.ex"]
			claims:         ["claim.rls_tenant_isolation"]
		}
		"behavior.review_quorum_evaluation": {
			summary:           "Evaluate declarative Draft-to-Ready and Ready-to-Merge PR review quorum policies with exact bipartite disjoint slot matching."
			inputs:            ["ReviewPolicySpec", "ReviewGroupSpec", "PrReviewSnapshot"]
			outputs:           ["PolicyEvaluation"]
			surfaces:          ["surface.cli"]
			implemented_by:    ["py/tau/domain/review_policy.py"]
			conformance_suite: "py/tests/test_review_policy_conformance.py"
			claims:            ["claim.review_quorum_governance"]
		}
		"behavior.release_rollout_reconciliation": {
			summary:           "Reconcile push-published attested releases across staged fleet targets with health-gated commit, automatic rollback to last known good, and release quarantine (#780)."
			inputs:            ["RolloutPolicySpec", "ReleaseArtifact", "TargetHealthProbe"]
			outputs:           ["RolloutTransition"]
			surfaces:          ["surface.cli", "surface.journal_http"]
			implemented_by:    ["py/tau/domain/release_rollout.py"]
			conformance_suite: "py/tests/test_release_rollout.py"
			claims:            ["claim.release_rollout_safety"]
		}
		"behavior.fleet_ci_reactor_scheduling": {
			summary:              "Schedule and lease private-repository CI jobs across priority-tiered fleet workers with pause drain, stale-epoch fencing, broker Check Run reconciliation, and bounded infra retries (#788)."
			inputs:               ["CiWorkerPoolSpec", "CiJobKey", "CiJobLease", "CiPublishIntent"]
			outputs:              ["CiLeaseGrant", "CiVerdictCommit", "CiCheckRunProjection"]
			surfaces:             ["surface.cli", "surface.journal_http"]
			implemented_by:       ["models/fleet_ci_reactor/fleet_ci_reactor.qnt", "ex/lib/tau/adapters/github_app/check_runs.ex"]
			multi_impl_rationale: "Quint models the reconciliation invariant. Elixir binds that behavior to the GitHub Check Run transport."
			conformance_suite:    "py/tests/test_fleet_ci_reactor_model.py"
			claims:               ["claim.fleet_ci_reactor_safety"]
		}
	}

	claims: {
		"claim.k3_combinator_laws": {
			goal:               "Decision graph K3 combinators satisfy order invariance, short-circuit, fail dominance, and monotonicity."
			property_class:     "algebraic"
			subjects:           ["process.tau_cli", "surface.cli"]
			required_evidence:  "model_checked"
			observed_evidence:  "model_checked"
			conformance_bridge: "py/tests/test_decision_graph_itf_replay.py"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
		"claim.journal_outbox_once": {
			goal:               "Journal capture and outbox relay deliver each record idempotently without loss or duplication."
			property_class:     "safety"
			subjects:           ["process.tau_server", "store.journal_records", "store.local_outbox"]
			required_evidence:  "model_checked"
			observed_evidence:  "simulated"
			conformance_bridge: "ex/test/tau/contracts/journal_conformance_test.exs"
			assumptions:        ["assumption.postgres_rls_enforced"]
			open_defeaters:     []
		}
		"claim.rls_tenant_isolation": {
			goal:               "Visibility-scoped journal queries never leak records outside caller-allowed visibilities."
			property_class:     "hyperproperty"
			subjects:           ["process.tau_server", "store.journal_records", "surface.journal_http"]
			required_evidence:  "model_checked"
			observed_evidence:  "model_checked"
			conformance_bridge: "ex/test/tau/contracts/journal_conformance_test.exs"
			assumptions:        ["assumption.postgres_rls_enforced"]
			open_defeaters:     []
		}
		"claim.single_owner_placement": {
			goal:           "Every fleet-scoped owner store is hosted by backing.postgres under process.tau_server with zero local-disk shadow owners."
			property_class: "structural"
			subjects: [
				"store.journal_records",
				"store.pr_records",
				"store.deck_state",
				"store.classification_telemetry",
				"store.gate_ladder",
				"store.usage_metrics",
				"store.ci_telemetry",
				"store.agent_mail",
				"store.rollout_state",
				"store.ci_reactor_state",
			]
			required_evidence:  "types"
			observed_evidence:  "types"
			conformance_bridge: "py/tests/test_system_model_extractor.py"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
		"claim.single_active_stack": {
			goal:               "At most one active PR stack targets trunk at a time unless an explicit exemption is recorded."
			property_class:     "safety"
			subjects:           ["process.tau_cli", "backing.github", "surface.cli"]
			required_evidence:  "simulated"
			observed_evidence:  "simulated"
			conformance_bridge: "models/stack_operations/stack_operations.qnt"
			assumptions:        ["assumption.github_linear_stack_retarget"]
			open_defeaters:     []
		}
		"claim.no_private_leak": {
			goal:               "No overlay names, secrets, or internal hostnames cross the public repository boundary."
			property_class:     "safety"
			subjects:           ["process.tau_cli", "surface.git_hooks"]
			required_evidence:  "runtime_monitor"
			observed_evidence:  "runtime_monitor"
			conformance_bridge: "mise run check"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
		"claim.assurance_calibration": {
			goal:               "Classifier promotion and blocking gates are backed by calibrated ground-truth rework outcomes."
			property_class:     "statistical"
			subjects:           ["store.classification_telemetry", "store.gate_ladder", "process.tau_cli"]
			required_evidence:  "runtime_monitor"
			observed_evidence:  "simulated"
			conformance_bridge: "models/rework_outcome_harvesting/rework_outcome_harvesting.qnt"
			assumptions:        ["assumption.calibration_labels_unbiased"]
			open_defeaters:     ["Enforcing graduation requires n >= n_min_positive_prs matured ground-truth positives"]
		}
		"claim.three_principal_sovereignty": {
			goal:               "Every merged PR requires human sovereign approval and reviewer check passage; no GitHub App holds approve_pr or bypass_protect_main."
			property_class:     "safety"
			subjects:           ["principal.human_sovereign", "principal.integrator_app", "principal.reviewer_app", "store.github_app_vault"]
			required_evidence:  "simulated"
			observed_evidence:  "simulated"
			conformance_bridge: "models/principal_authority/principal_authority.qnt"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
		"claim.trust_boundary_isolation": {
			goal:               "Every GitHub write action (including code reviews and check runs) is performed only by a principal in the target repository's trust boundary."
			property_class:     "safety"
			subjects:           ["boundary.primary", "boundary.external_advisory", "repo_binding.primary_managed", "repo_binding.external_advisory"]
			required_evidence:  "simulated"
			observed_evidence:  "simulated"
			conformance_bridge: "models/principal_authority/principal_authority.qnt"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
		"claim.auto_merge_pointer_safety": {
			goal:               "At most one open PR per repository has GitHub auto-merge armed, and its base branch is always main."
			property_class:     "safety"
			subjects:           ["principal.integrator_app", "backing.github", "process.tau_server"]
			required_evidence:  "simulated"
			observed_evidence:  "simulated"
			conformance_bridge: "models/principal_authority/principal_authority.qnt"
			assumptions:        ["assumption.github_linear_stack_retarget"]
			open_defeaters:     []
		}
		"claim.review_quorum_governance": {
			goal:               "Every Ready PR satisfies tier-1 review quorum with zero open feedback and green CI, and every merged PR satisfies both Draft-to-Ready and a disjoint human-sovereign tier-2 quorum on the current head."
			property_class:     "safety"
			subjects:           ["group.tier_1", "group.tier_2", "review_policy.default_managed", "behavior.review_quorum_evaluation", "principal.reviewer_app", "principal.human_sovereign"]
			required_evidence:  "simulated"
			observed_evidence:  "simulated"
			conformance_bridge: "py/tests/test_review_quorum_policy_itf_replay.py"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
		"claim.release_rollout_safety": {
			goal:               "Every staged fleet rollout enforces monotonic attested SemVer promotion, prior-stage health gating, automatic rollback to last known good on probe failure, and quarantine of failed releases without retry thrash."
			property_class:     "safety"
			subjects:           ["rollout_policy.default_managed", "target.control_plane_journal", "target.fleet_workstation_cli", "target.downstream_overlay_pin", "store.rollout_state", "behavior.release_rollout_reconciliation"]
			required_evidence:  "simulated"
			observed_evidence:  "simulated"
			conformance_bridge: "py/tests/test_release_rollout_itf_replay.py"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
		"claim.fleet_ci_reactor_safety": {
			goal:               "Every private-repository fleet CI job enforces deduplicated initial generations, priority-tiered grace failover, live-lease drain on pause, monotonic lease-epoch fencing, exact Check Run reconciliation against the designated CI App and verdict, and bounded infra retry exhaustion without false greens."
			property_class:     "safety"
			subjects:           ["ci_pool.primary_private", "ci_worker.tier1_primary", "ci_worker.tier2_fallback", "principal.ci_app", "store.ci_reactor_state", "behavior.fleet_ci_reactor_scheduling"]
			required_evidence:  "simulated"
			observed_evidence:  "simulated"
			conformance_bridge: "models/fleet_ci_reactor/fleet_ci_reactor.qnt"
			assumptions:        ["assumption.cue_single_source_of_truth"]
			open_defeaters:     []
		}
	}
}
