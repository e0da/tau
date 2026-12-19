// Declarative multi-question PR file review bundle (#583, REQ-11).
// Validated against schemas/classification.cue (#TaskBundle).

name:        "pr_file_review"
description: "Per-file PR patch classification bundle (change_kind, needs_test, risk) over native POST /v1/systemone."
tasks: [
	{
		name:         "change_kind"
		description:  "Classify the primary kind of change in this file patch."
		kind:         "choice"
		instructions: "Classify the primary kind of change in this unified diff file patch."
		labels: [
			{
				name:        "feature"
				description: "Adds new user-facing or system functionality."
			},
			{
				name:        "bugfix"
				description: "Fixes a defect, regression, or incorrect behavior."
			},
			{
				name:        "refactor"
				description: "Restructures existing code without changing external behavior."
			},
			{
				name:        "test"
				description: "Adds or updates automated tests or test fixtures."
			},
			{
				name:        "docs"
				description: "Updates documentation, specs, models, or comments."
			},
			{
				name:        "config"
				description: "Updates configuration, schemas, build files, or tooling."
			},
		]
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "needs_test"
		description:  "Determine whether this file patch requires automated tests."
		kind:         "noul"
		instructions: "This file change introduces or alters runtime behavior that requires automated tests."
		noul_criteria: {
			true:  "The patch adds or modifies executable runtime logic, edge cases, or error handling that should be covered by automated tests."
			false: "The patch only touches documentation, comments, static config, or tests themselves."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
	{
		name:         "risk"
		description:  "Assess the review risk level of this file patch."
		kind:         "score"
		instructions: "Rate the review risk of this file patch from low to critical."
		score_levels: [
			"low",
			"moderate",
			"high",
			"critical",
		]
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
	},
]
