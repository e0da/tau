package schemas

// Assurance Control Loop policy schema (e0da/tau#633).
// Overlays unify with this single-file contract to configure domain leaves,
// evidence producers, typed label sources, maturity windows, and cost weights.

#CostWeights: {
	c_fn:    *10 | (number & >=0)
	c_fp:    *1 | (number & >=0)
	c_s2:    *2 | (number & >=0)
	c_human: *5 | (number & >=0)
}

#EvidenceProducer: {
	command:       string & !=""
	freshness_key: string & !=""
	observe_only:  *false | true
}

#TruthLabelKind: "revert" |
	"fix_pr" |
	"miss_issue" |
	"prod_bug" |
	"human_uat" |
	"review_defect_found"

#DiagnosticLabelKind: "agreement_l3_l4" |
	"review_clean" |
	"randomized_audit"

#LabelSourceKind: #TruthLabelKind | #DiagnosticLabelKind

#GraduationRecord: {
	config_hash: string & !=""
	eval_report: string & !=""
	positives:   int & >=9
}

#AssurancePolicy: {
	mode:                 *"advisory" | "enforcing"
	costs:                #CostWeights
	max_human_queue_rate: *(0.20) | (number & >0 & <=1)
	audit_pass_rate:      *(0.10) | (number & >=0 & <=1)
	audit_human_rate:     *(0.0) | (number & >=0 & <=1)
	// Derived from Beta / Conformal Risk Control math: alpha = 0.1 becomes
	// non-trivial at ~9 positive PRs, with ~2 misses tolerated at 25 positives.
	n_min_positive_prs: *25 | (int & >=9)
	maturity_days:      *2 | (int & >=1)

	evidence_producers?: [string]: #EvidenceProducer
	truth_label_sources?: [...#TruthLabelKind]
	diagnostic_label_sources?: [...#DiagnosticLabelKind]
	observe_only_controllers?: [...(string & !="")]
	graduation?: #GraduationRecord & {
		positives: int & >=n_min_positive_prs
	}

	// Fail-safe: enforcing mode requires at least one truth label source and a
	// graduation record with positives >= n_min_positive_prs.
	if mode == "enforcing" {
		truth_label_sources: [#TruthLabelKind, ...#TruthLabelKind]
		graduation: #GraduationRecord & {
			positives: int & >=n_min_positive_prs
		}
	}
}

assurance: #AssurancePolicy & {
	mode:                 "advisory"
	costs:                #CostWeights
	max_human_queue_rate: 0.20
	audit_pass_rate:      0.10
	audit_human_rate:     0.0
	n_min_positive_prs:   25
	maturity_days:        2
	evidence_producers: {}
	truth_label_sources: []
	diagnostic_label_sources: []
	observe_only_controllers: []
}
