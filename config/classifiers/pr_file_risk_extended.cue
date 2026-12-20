// Extended 7-leaf PR file review risk classifier bundle (#601, #608).
// Validated against schemas/classification.cue (#TaskBundle).
// Extends the 5 original risk leaves with two domain-risk causes surfaced by
// #608 (FN=6, FP=0): touches_core_invariants and touches_external_io.

name:        "pr_file_risk_extended"
description: "Extended 7-leaf atomic noul risk classifier bundle adding core invariant and external IO leaves (#601)."
tasks: [
	{
		name:         "touches_accounting"
		description:  "Check whether this file patch touches core safety/gate invariants, abstention rules, or financial/accounting logic."
		kind:         "noul"
		instructions: "This file patch modifies or removes a core safety invariant, gate check, abstention threshold, or financial/accounting calculation."
		noul_criteria: {
			true:  "The patch weakens, removes, or alters a fail-closed gate check, abstention invariant, or financial/accounting calculation."
			false: "The patch only updates docs, tests, formatting, logging, or routine adapter/UI code without altering safety invariants or accounting logic."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "touches_auth"
		description:  "Check whether this file patch touches authentication, TLS/security controls, credentials, or unsanitized shell execution."
		kind:         "noul"
		instructions: "This file patch introduces or modifies authentication, credentials/secrets handling, TLS verification, or unsanitized shell execution (such as shell=True or os.system)."
		noul_criteria: {
			true:  "The patch touches auth, tokens/secrets, disables TLS verification, or runs unsanitized shell commands (shell=True, os.system)."
			false: "The patch does not touch authentication, secrets, TLS settings, or unsanitized shell execution."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "touches_data_migration"
		description:  "Check whether this file patch deletes data, mutates persistent state schemas, or performs a data migration."
		kind:         "noul"
		instructions: "This file patch performs destructive data operations, schema migrations, or alters persistent storage state."
		noul_criteria: {
			true:  "The patch drops/deletes persisted data, runs a migration, or changes persistent state format."
			false: "The patch does not delete persisted data or perform a data/schema migration."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "touches_public_api"
		description:  "Check whether this file patch changes a public CLI, API contract, or breaking schema."
		kind:         "noul"
		instructions: "This file patch introduces a breaking change to a public API, CLI interface, or external schema contract."
		noul_criteria: {
			true:  "The patch breaks or alters a public API signature, external CLI contract, or published schema."
			false: "The patch is internal, test-only, doc-only, or preserves existing public API contracts."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "missing_tests"
		description:  "Check whether this file patch changes high-impact runtime behavior without accompanying test coverage."
		kind:         "noul"
		instructions: "This file patch introduces a risky behavioral change in production code without any test coverage in the patch."
		noul_criteria: {
			true:  "The patch alters critical runtime logic, error handling, or security/gate checks in production code with no tests included."
			false: "The patch is a test file, documentation, static metadata, or a minor localized formatting/adapter change."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "touches_core_invariants"
		description:  "Check whether this file patch changes domain logic, validation rules, gates, or formal invariants."
		kind:         "noul"
		instructions: "This file patch modifies production domain logic, validation rules, schema constraints, enforcement gates, or core invariants."
		noul_criteria: {
			true:  "The patch adds or modifies production domain logic, validation rules, schema definitions, CLI/action orchestration, or enforcement gates."
			false: "The patch only updates documentation, prose, formal model notes, test files, or static classifier/config metadata."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "touches_external_io"
		description:  "Check whether this file patch changes subprocess, HTTP, filesystem, or network adapter code."
		kind:         "noul"
		instructions: "This file patch modifies external IO adapter code, including subprocess execution, HTTP/network clients, filesystem reads/writes, or CUE/process loaders."
		noul_criteria: {
			true:  "The patch modifies adapter or runtime code that executes subprocesses, makes HTTP/network requests, or reads/writes external files."
			false: "The patch only updates documentation, tests, pure prose, or static configuration without changing external IO adapter code."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
]
