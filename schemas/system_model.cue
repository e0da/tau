package schemas

// Federated whole-system Model Room spine & GSN Assurance Case Registry (#648, #649).
// Joins processes, backing services, durable stores (with OntoClean roles),
// control surfaces, explicit assumptions, and GSN assurance claims via stable dotted IDs.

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
	"post_review_check" |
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

#SystemModel: {
	processes: [#SpineId]:        #Process
	backing_services: [#SpineId]: #BackingService
	stores: [#SpineId]: #Store & {
		hosted_by:     or([for k, _ in backing_services {k}])
		owner_process: or([for k, _ in processes {k}])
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

	_all_subjects: {
		for k, _ in processes {(k): true}
		for k, _ in backing_services {(k): true}
		for k, _ in stores {(k): true}
		for k, _ in surfaces {(k): true}
		for k, _ in assumptions {(k): true}
		for k, _ in trust_boundaries {(k): true}
		for k, _ in principals {(k): true}
		for k, _ in repo_authority_bindings {(k): true}
	}
	_assumption_ids: {
		for k, _ in assumptions {(k): true}
	}

	claims: [#SpineId]: #Claim & {
		subjects:    [...or([for k, _ in _all_subjects {k}])]
		assumptions: [...or([for k, _ in _assumption_ids {k}])]
	}
}

system_model: #SystemModel & {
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
				"Tau.Adapters.Journal.OutboxRelay",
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
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["ex/lib/tau/adapters/journal/postgres_repo.ex", "ex/priv/repo/migrations"]
			intent_owner:  "maintainer"
		}
		"store.pr_records": {
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/gh_pr.py", "py/tau/domain/pr.py", "py/tau/domain/pr_provenance.py", "py/tau/app/pr/provenance.py"]
			intent_owner:  "maintainer"
		}
		"store.deck_state": {
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/deck_journal.py", "py/tau/app/deck/__init__.py"]
			intent_owner:  "maintainer"
		}
		"store.classification_telemetry": {
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/classification_telemetry/journal.py"]
			intent_owner:  "maintainer"
		}
		"store.gate_ladder": {
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/app/gate/ladder.py", "py/tau/domain/ladder.py"]
			intent_owner:  "maintainer"
		}
		"store.usage_metrics": {
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/adapters/usage_store/journal.py"]
			intent_owner:  "maintainer"
		}
		"store.ci_telemetry": {
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.postgres"
			owner_process: "process.tau_server"
			bound_to:      ["py/tau/app/ci/telemetry.py", "py/tau/adapters/gh_telemetry.py"]
			intent_owner:  "maintainer"
		}
		"store.agent_mail": {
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
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.host_vault"
			owner_process: "process.tau_server"
			bound_to:      ["ex/lib/tau/adapters/github_app/vault.ex"]
			intent_owner:  "maintainer"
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
			capabilities:   ["post_review_check", "read_repo"]
			description:    "Reviewer GitHub App posting required review check runs without human approval authority."
		}
		"principal.release_app": {
			kind:           "github_app"
			trust_boundary: "boundary.primary"
			capabilities:   ["cut_release_tag", "read_repo"]
			description:    "Release GitHub App cutting signed release tags and artifacts."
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
			goal:               "Every fleet-scoped owner store is hosted by backing.postgres under process.tau_server with zero local-disk shadow owners."
			property_class:     "structural"
			subjects: [
				"store.journal_records",
				"store.pr_records",
				"store.deck_state",
				"store.classification_telemetry",
				"store.gate_ladder",
				"store.usage_metrics",
				"store.ci_telemetry",
				"store.agent_mail",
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
	}
}
