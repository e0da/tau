package schemas

import "list"

// Type definitions for the federated whole-system Model Room spine & GSN Assurance Case Registry (#648, #649, #680).
// Data instances live in schemas/system_model.cue.

#SpineId: =~"^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$"

#ProcessWorkspace: "py" | "ex" | "external"
#ProcessKind:      "invocation" | "daemon" | "service"

#StoreRole:   "owner" | "mirror" | "cache" | "outbox"
#StoreScope:  "process" | "machine" | "fleet"
#IntentOwner: "maintainer" | "agent"

#AssumptionStatus: "verified" | "monitored" | "unverified"

#PropertyClass:
	"structural" |
		"algebraic" |
		"safety" |
		"liveness" |
		"statistical" |
		"hyperproperty"

// Evidence strength within the applicable verification tier. Acceptance and
// replay artifacts are recorded separately from the ranked proof obligations.
#EvidenceLevel:
	"types" |
		"db_constraint" |
		"pbt" |
		"mutation" |
		"simulated" |
		"model_checked" |
		"bounded_symbolic" |
		"inductive" |
		"lean_proved" |
		"runtime_monitor"

#Process: {
	workspace:            #ProcessWorkspace
	kind:                 #ProcessKind
	bound_to:             [...(string & !="")]
	supervised_children?: [...(string & !="")]
}

#BackingService: {
	kind:        string & !=""
	description: string & !=""
}

#Store: {
	archetype?:    #ArchetypeId
	extra_traits?: {[#TraitId]: true}
	exemptions?:   [...#Exemption]
	role:          #StoreRole
	scope:         #StoreScope
	hosted_by:     #SpineId
	owner_process: #SpineId
	bound_to:      [...(string & !="")]
	intent_owner:  #IntentOwner

	// Structural placement invariant (#649): a fleet-scoped owner store
	// MUST NOT be hosted on machine-local filesystem.
	if scope == "fleet" && role == "owner" {
		hosted_by: !="backing.local_fs"
	}
}

#Surface: {
	kind:     string & !=""
	bound_to: [...(string & !="")]
}

#Assumption: {
	statement:     string & !=""
	monitored_by?: string & !=""
	status:        #AssumptionStatus
	owner:         #IntentOwner
}

#TransitionalAdapterReasonKind: "migration_in_flight"

#TransitionalStoreAdapter: {
	path:           string & =~"^py/tau/adapters/.+\\.py$"
	store?:         #SpineId
	reason_kind:    #TransitionalAdapterReasonKind
	tracking_issue: string & =~"\\S"
	sunset_trigger: string & =~"\\S"
}

#Behavior: {
	id?:                   #SpineId
	summary:               string & =~"\\S"
	inputs?:               [...(string & =~"\\S")]
	outputs?:              [...(string & =~"\\S")]
	surfaces?:             [...#SpineId]
	implemented_by:        [string & =~"\\S", ...(string & =~"\\S")] & list.UniqueItems()
	multi_impl_rationale?: string & =~"\\S"
	conformance_suite?:    string & =~"\\S"
	claims?:               [...#SpineId]

	// Redundancy guard (#672): any behavior implemented in more than one place
	// MUST declare both multi_impl_rationale and conformance_suite.
	if len(implemented_by) > 1 {
		multi_impl_rationale!: string & =~"\\S"
		conformance_suite!:    string & =~"\\S"
	}
}

#Claim: {
	goal:               string & !=""
	property_class:     #PropertyClass
	subjects:           [#SpineId, ...#SpineId]
	required_evidence:  #EvidenceLevel
	observed_evidence:  #EvidenceLevel
	conformance_bridge: string & !=""
	assumptions:        [...#SpineId]
	open_defeaters:     [...(string & !="")]
}

#AuthorityProfile: "three_principal" | "advisory"

#TrustBoundary: {
	description:       string & !=""
	allowed_harnesses: [string & !="", ...(string & !="")]
	authority_profile: #AuthorityProfile
}

#CapabilityName:
	"open_pr" |
		"push_branch" |
		"approve_pr" |
		"post_pr_review" |
		"post_review_check" |
		"post_ci_check" |
		"arm_auto_merge" |
		"cut_release_tag" |
		"bypass_protect_main" |
		"read_repo"

#PrincipalKind: "human_sovereign" | "github_app"

#Principal: {
	kind:           #PrincipalKind
	trust_boundary: #SpineId
	capabilities:   [...#CapabilityName]
	description:    string & !=""

	// Human sovereignty invariant (#665): GitHub App principals MUST NOT
	// hold approve_pr or bypass_protect_main.
	if kind == "github_app" {
		capabilities: [...(!="approve_pr" & !="bypass_protect_main")]
	}
}

#RepoAuthorityBinding: {
	trust_boundary:      #SpineId
	author_principal?:   #SpineId
	review_principal?:   #SpineId
	approver_principal?: #SpineId
	authority_profile:   #AuthorityProfile
}

// Declarative role-and-group PR review quorum policy schemas (#772).
#ReviewGroupMemberKind: "human_sovereign" | "github_app" | "any"

#ReviewGroup: {
	description:    string & !=""
	trust_boundary: #SpineId
	member_kind:    #ReviewGroupMemberKind
	members:        [#SpineId, ...#SpineId] & list.UniqueItems()
}

#QuorumRequirement: {
	group:          #SpineId
	min_approvals:  int & >=1
	exclude_author: true
	allow_overlap:  *false | bool
	path_globs?:    [string & !="", ...(string & !="")]
}

#MergeMethod: "merge" | "squash" | "rebase"

#DraftToReadyPolicy: {
	quorums:                           [#QuorumRequirement, ...#QuorumRequirement]
	require_ci_green:                  true
	require_zero_unresolved_threads:   true
	require_zero_changes_requested:    true
	require_zero_unresolved_decisions: *true | bool
}

#ReadyToMergePolicy: {
	require_draft_to_ready:  true
	quorums:                 [#QuorumRequirement, ...#QuorumRequirement]
	stacked_merge_method:    "merge" | "rebase"
	standalone_merge_method: #MergeMethod
}

#ReviewPolicy: {
	description:    string & !=""
	trust_boundary: #SpineId
	draft_to_ready: #DraftToReadyPolicy
	ready_to_merge: #ReadyToMergePolicy
}

// Declarative push-release to pull-reconciled fleet rollout policy schemas (#780).
#RolloutChannel:      "stable" | "prerelease"
#RolloutStageKind:    "control_plane" | "fleet_host" | "overlay_pin"
#RolloutArtifactKind: "container_image" | "cli_bundle" | "overlay_pin_pr"

#RolloutTarget: {
	description:         string & !=""
	kind:                #RolloutStageKind
	stage:               int & >=1
	channel:             #RolloutChannel
	artifact_kind:       #RolloutArtifactKind
	trust_boundary:      #SpineId
	require_attestation: *true | bool
	health_probe:        string & !=""

	// Stage placement invariants (#780):
	// control_plane targets MUST run in stage 1; fleet_host and overlay_pin MUST run in stage >= 2.
	if kind == "control_plane" {
		stage: 1
	}
	if kind == "fleet_host" || kind == "overlay_pin" {
		stage: >=2
	}

	// Stable release channel MUST enforce provenance attestation (#780).
	if channel == "stable" {
		require_attestation: true
	}
}

#RolloutPolicy: {
	description:                 string & !=""
	trust_boundary:              #SpineId
	require_monotonic_semver:    true
	auto_rollback_on_failure:    true
	quarantine_failed_release:   true
	require_prior_stage_healthy: true
	targets: [#SpineId]: #RolloutTarget
}

// Event-driven fleet CI reactor & priority-tiered worker pool schemas (#788).
#CiWorkerAvailability: "active" | "draining" | "paused"
#CiWorkerPauseReason:  "manual" | "battery_low" | "cpu_high" | "maintenance"
#CiRepoVisibility:     "private"
#CiPublishIntentStatus: "pending" | "uncertain" | "published" | "superseded"

#CiWorkerPausePolicy: {
	manual_allowed:     *true | bool
	allowed_reasons:    [#CiWorkerPauseReason, ...#CiWorkerPauseReason] & list.UniqueItems()
	drain_active_lease: true
	auto_pause_triggers?: [...(string & !="")]
}

#CiJobKey: {
	repository_id: string & !=""
	commit_sha:    string & =~"^[0-9a-f]{40}$"
	check_name:    string & !=""
}

#CiJobLease: {
	job_key:          #CiJobKey
	rerun_generation: int & >=1
	lease_epoch:      int & >=1
	worker_id:        #SpineId
	expires_at_epoch: int & >=1
}

#CiPublishIntent: {
	job_key:          #CiJobKey
	rerun_generation: int & >=1
	external_id:      string & !=""
	status:           #CiPublishIntentStatus
	check_run_id?:    int & >=1
}

#CiWorkerNode: {
	description:    string & !=""
	priority:       int & >=1 & <=10
	trust_boundary: #SpineId
	availability:   #CiWorkerAvailability
	capabilities:   [string & !="", ...(string & !="")] & list.UniqueItems()
	pause_policy?:  #CiWorkerPausePolicy
	pause_reason?:  #CiWorkerPauseReason
}

#CiWorkerPool: {
	description:              string & !=""
	trust_boundary:           #SpineId
	ci_principal:             #SpineId
	repo_visibility:          #CiRepoVisibility
	reject_fork_prs:          true
	failover_grace_seconds:   int & >=1
	heartbeat_stale_seconds:  int & >=1
	max_infra_retries:        int & >=1
	pending_rerequest_blocks: *true | bool
	workers: [#SpineId]:      #CiWorkerNode
}

#SystemModel: {
	traits: [#TraitId]: #Trait
	_defined_traits: close({
		for k, _ in traits {
			(k)?: true
		}
	})
	archetypes: [#ArchetypeId]: #Archetype & {
		traits: _defined_traits
	}

	processes: [#SpineId]:        #Process
	backing_services: [#SpineId]: #BackingService
	stores: [#SpineId]: #Store & {
		hosted_by:     or([for k, _ in backing_services {k}])
		owner_process: or([for k, _ in processes {k}])
		archetype?:    or([for k, _ in archetypes {k}])
		extra_traits?: _defined_traits
		exemptions?: [...(#Exemption & {
			trait: or([for k, _ in traits {k}])
		})]

		_declared_traits: {
			if archetype != _|_ {
				for tid, _ in archetypes[archetype].traits {
					(tid): true
				}
			}
			if extra_traits != _|_ {
				for tid, _ in extra_traits {
					(tid): true
				}
			}
		}

		_exempt_ids: [
			if exemptions != _|_ {
				for e in exemptions {e.trait}
			},
		]

		_exemption_checks: {
			if exemptions != _|_ {
				for i, e in exemptions {
					"\(i)": {
						declared:   _declared_traits[e.trait] & true
						exemptable: traits[e.trait].guaranteed & false
					}
				}
			}
		}

		for tid, _ in _declared_traits {
			if !list.Contains(_exempt_ids, tid) {
				traits[tid].#constraint
			}
		}
	}
	surfaces: [#SpineId]:    #Surface
	assumptions: [#SpineId]: #Assumption

	trust_boundaries: [#SpineId]: #TrustBoundary
	principals: [#SpineId]: #Principal & {
		trust_boundary: or([for k, _ in trust_boundaries {k}])
	}
	repo_authority_bindings: [#SpineId]: #RepoAuthorityBinding & {
		trust_boundary:      or([for k, _ in trust_boundaries {k}])
		authority_profile:   trust_boundaries[trust_boundary].authority_profile
		approver_principal?: or([for k, _ in principals {k}])
		author_principal?:   or([for k, _ in principals {k}])
		review_principal?:   or([for k, _ in principals {k}])

		// Zero cross-boundary GitHub writes invariant (#665):
		// Every bound principal must belong to the repo's trust_boundary.
		if approver_principal != _|_ {
			_approver_tb: principals[approver_principal].trust_boundary
			_approver_tb: trust_boundary
		}
		if author_principal != _|_ {
			_author_tb: principals[author_principal].trust_boundary
			_author_tb: trust_boundary
		}
		if review_principal != _|_ {
			_review_tb: principals[review_principal].trust_boundary
			_review_tb: trust_boundary
		}
		if authority_profile == "three_principal" {
			approver_principal!: #SpineId
			_approver_kind:      principals[approver_principal].kind
			_approver_kind:      "human_sovereign"
			if author_principal != _|_ && review_principal != _|_ {
				_distinct_author_reviewer: true & (author_principal != review_principal)
			}
		}
	}

	review_groups?: [#SpineId]: #ReviewGroup & {
		trust_boundary: or([for k, _ in trust_boundaries {k}])
		member_kind:    #ReviewGroupMemberKind
		members:        [...or([for k, _ in principals {k}])]

		// Zero cross-boundary membership and strict member_kind enforcement (#772):
		// A github_app principal can never enter a human_sovereign review group.
		_member_checks: {
			for i, m in members {
				"\(i)": {
					tb: principals[m].trust_boundary
					tb: trust_boundary
					if member_kind != "any" {
						kind: principals[m].kind
						kind: member_kind
					}
				}
			}
		}
	}

	review_policies?: [#SpineId]: #ReviewPolicy & {
		trust_boundary: or([for k, _ in trust_boundaries {k}])
		draft_to_ready: #DraftToReadyPolicy
		ready_to_merge: #ReadyToMergePolicy

		_draft_quorum_groups: [for q in draft_to_ready.quorums {q.group}] & list.UniqueItems()
		_merge_quorum_groups: [for q in ready_to_merge.quorums {q.group}] & list.UniqueItems()

		_draft_quorum_checks: {
			for i, q in draft_to_ready.quorums {
				"\(i)": {
					group_exists: q.group & or([for k, _ in review_groups {k}])
					tb:           review_groups[q.group].trust_boundary
					tb:           trust_boundary
					satisfiable:  true & (q.min_approvals <= len(review_groups[q.group].members))
				}
			}
		}

		_merge_quorum_checks: {
			for i, q in ready_to_merge.quorums {
				"\(i)": {
					group_exists: q.group & or([for k, _ in review_groups {k}])
					tb:           review_groups[q.group].trust_boundary
					tb:           trust_boundary
					satisfiable:  true & (q.min_approvals <= len(review_groups[q.group].members))
				}
			}
		}

		// Aggregate distinct-member satisfiability across unconditional allow_overlap: false quorums (#772).
		_draft_disjoint_quorums: [
			for q in draft_to_ready.quorums
			if q.path_globs == _|_ && q.allow_overlap == false {
				q
			},
		]
		_draft_disjoint_min_sum: list.Sum([for q in _draft_disjoint_quorums {q.min_approvals}])
		_draft_disjoint_member_set: {
			for q in _draft_disjoint_quorums
			for m in review_groups[q.group].members {
				(m): true
			}
		}
		_draft_disjoint_satisfiable: true & (_draft_disjoint_min_sum <= len(_draft_disjoint_member_set))

		_merge_disjoint_quorums: [
			for q in ready_to_merge.quorums
			if q.path_globs == _|_ && q.allow_overlap == false {
				q
			},
		]
		_merge_disjoint_min_sum: list.Sum([for q in _merge_disjoint_quorums {q.min_approvals}])
		_merge_disjoint_member_set: {
			for q in _merge_disjoint_quorums
			for m in review_groups[q.group].members {
				(m): true
			}
		}
		_merge_disjoint_satisfiable: true & (_merge_disjoint_min_sum <= len(_merge_disjoint_member_set))

		_combined_disjoint_quorums: list.Concat([_draft_disjoint_quorums, _merge_disjoint_quorums])
		_combined_disjoint_min_sum: list.Sum([for q in _combined_disjoint_quorums {q.min_approvals}])
		_combined_disjoint_member_set: {
			for q in _combined_disjoint_quorums
			for m in review_groups[q.group].members {
				(m): true
			}
		}
		_combined_disjoint_satisfiable: true & (_combined_disjoint_min_sum <= len(_combined_disjoint_member_set))

		// Human sovereignty at CUE compile time (#665, #772):
		// ready_to_merge.quorums MUST include at least one unconditional human_sovereign group.
		_human_quorums: [
			for q in ready_to_merge.quorums
			if review_groups[q.group].member_kind == "human_sovereign" && q.path_globs == _|_ {
				q
			},
		]
		_has_human_quorum: true & (len(_human_quorums) >= 1)
	}

	rollout_policies?: [#SpineId]: #RolloutPolicy & {
		trust_boundary: or([for k, _ in trust_boundaries {k}])
		targets: [#SpineId]: #RolloutTarget

		// Zero cross-boundary rollout targets (#780):
		// every target must belong to a declared trust boundary matching its policy.
		_target_checks: {
			for tid, t in targets {
				(tid): {
					tb_exists: t.trust_boundary & or([for k, _ in trust_boundaries {k}])
					tb:        t.trust_boundary
					tb:        trust_boundary
				}
			}
		}

		// Every rollout policy MUST declare at least one target and at least one stage-1 control_plane target (#780).
		_has_targets: true & (len(targets) >= 1)
		_stage1_control_plane_targets: [
			for tid, t in targets
			if t.stage == 1 && t.kind == "control_plane" {
				tid
			},
		]
		_has_stage1_control_plane: true & (len(_stage1_control_plane_targets) >= 1)

		// Every rollout stage N > 1 MUST have at least one stage N-1 target (no stage gaps, #780).
		_stage_contiguity: {
			for tid, t in targets if t.stage > 1 {
				(tid): true & (len([
					for _, prev in targets
					if prev.stage == t.stage - 1 {
						prev
					},
				]) >= 1)
			}
		}
	}

	ci_worker_pools?: [#SpineId]: #CiWorkerPool & {
		trust_boundary: or([for k, _ in trust_boundaries {k}])
		ci_principal:   or([for k, _ in principals {k}])
		workers: [#SpineId]: #CiWorkerNode

		// Dedicated CI principal must be a github_app in the same trust boundary with post_ci_check (#788).
		_ci_principal_checks: {
			kind:     principals[ci_principal].kind & "github_app"
			tb:       principals[ci_principal].trust_boundary
			tb:       trust_boundary
			can_post: true & list.Contains(principals[ci_principal].capabilities, "post_ci_check")
		}

		// Dedicated CI principal MUST be distinct from integrator, review, and approver principals (#665, #772, #788).
		_ci_principal_distinct: {
			for bid, b in repo_authority_bindings if b.trust_boundary == trust_boundary {
				(bid): {
					if b.author_principal != _|_ {
						not_author: true & (ci_principal != b.author_principal)
					}
					if b.review_principal != _|_ {
						not_reviewer: true & (ci_principal != b.review_principal)
					}
					if b.approver_principal != _|_ {
						not_approver: true & (ci_principal != b.approver_principal)
					}
				}
			}
		}

		// Trust-boundary parity between pool and every worker (#788).
		_worker_checks: {
			for wid, w in workers {
				(wid): {
					tb_exists: w.trust_boundary & or([for k, _ in trust_boundaries {k}])
					tb:        w.trust_boundary
					tb:        trust_boundary
				}
			}
		}

		// Every CI worker pool MUST declare at least one worker, at least one Tier-1 worker,
		// and contiguous priority tiers (no gaps, #788).
		_has_workers: true & (len(workers) >= 1)
		_has_tier1_worker: true & (len([
			for wid, w in workers
			if w.priority == 1 {
				wid
			},
		]) >= 1)
		_priority_contiguity: {
			for wid, w in workers if w.priority > 1 {
				(wid): true & (len([
					for _, prev in workers
					if prev.priority == w.priority - 1 {
						prev
					},
				]) >= 1)
			}
		}
	}

	_surface_ids: {
		for k, _ in surfaces {(k): true}
	}
	_claim_ids: {
		for k, _ in claims {(k): true}
	}
	transitional_store_adapters?: [#SpineId]: #TransitionalStoreAdapter & {
		store?: or([for k, _ in stores {k}])
	}
	if transitional_store_adapters != _|_ {
		_transitional_adapter_paths: [for _, a in transitional_store_adapters {a.path}] & list.UniqueItems()
	}

	behaviors?: [#SpineId]: #Behavior & {
		surfaces?: [...or([for k, _ in _surface_ids {k}])]
		claims?:   [...or([for k, _ in _claim_ids {k}])]
	}

	_all_subjects: {
		for k, _ in processes {(k): true}
		for k, _ in backing_services {(k): true}
		for k, _ in stores {(k): true}
		for k, _ in surfaces {(k): true}
		for k, _ in assumptions {(k): true}
		for k, _ in trust_boundaries {(k): true}
		for k, _ in principals {(k): true}
		for k, _ in repo_authority_bindings {(k): true}
		if review_groups != _|_ {
			for k, _ in review_groups {(k): true}
		}
		if review_policies != _|_ {
			for k, _ in review_policies {(k): true}
		}
		if rollout_policies != _|_ {
			for k, p in rollout_policies {
				(k): true
				for tk, _ in p.targets {(tk): true}
			}
		}
		if ci_worker_pools != _|_ {
			for k, p in ci_worker_pools {
				(k): true
				for wk, _ in p.workers {(wk): true}
			}
		}
		if transitional_store_adapters != _|_ {
			for k, _ in transitional_store_adapters {(k): true}
		}
		if behaviors != _|_ {
			for k, _ in behaviors {(k): true}
		}
	}
	_assumption_ids: {
		for k, _ in assumptions {(k): true}
	}

	claims: [#SpineId]: #Claim & {
		subjects:    [...or([for k, _ in _all_subjects {k}])]
		assumptions: [...or([for k, _ in _assumption_ids {k}])]
	}
}
