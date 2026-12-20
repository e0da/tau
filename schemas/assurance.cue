package schemas

// Assurance Control Loop policy schema (TEP-12).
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

#LabelSourceKind: "revert" |
	"fix_pr" |
	"miss_issue" |
	"review_defect_found" |
	"review_clean" |
	"randomized_audit" |
	"agreement_l3_l4" |
	"prod_bug" |
	"human_uat"

#AssurancePolicy: {
	mode:                 *"advisory" | "enforcing"
	costs:                #CostWeights
	max_human_queue_rate: *(0.20) | (number & >0 & <=1)
	audit_pass_rate:      *(0.10) | (number & >=0 & <=1)
	audit_human_rate:     *(0.0) | (number & >=0 & <=1)
	n_min_prs:            *25 | (int & >=9)
	maturity_days:        *2 | (int & >=1)

	evidence_producers?: [string]: #EvidenceProducer
	label_sources?: [...#LabelSourceKind]
	observe_only_controllers?: [...(string & !="")]

	// Fail-safe: enforcing mode requires at least one typed label source.
	if mode == "enforcing" {
		label_sources: [#LabelSourceKind, ...#LabelSourceKind]
	}
}

assurance: #AssurancePolicy & {
	mode:                 "advisory"
	costs:                #CostWeights
	max_human_queue_rate: 0.20
	audit_pass_rate:      0.10
	audit_human_rate:     0.0
	n_min_prs:            25
	maturity_days:        2
	evidence_producers: {}
	label_sources: []
	observe_only_controllers: []
}
