package schemas

// Structured, versioned PR verdict record contract (#535, #668, #772, #811 regression).
// Bound to reviewer identity, exact PR number, exact 40-hex head SHA, substantive PR body
// digest, Axis 1/2 check, model/evidence checklist, and Axis 3 falsification evidence.

#VerdictRecordVersion: "tau.verdict_record.v1"
#VerdictRecordVerdict: "APPROVE" | "REQUEST_CHANGES" | "COMMENT"

#AttackLensId:
	"deployment_reality" |
	"hostile_input" |
	"concurrency_crash_replay" |
	"security_trust_boundary" |
	"silent_fallback_tautology" |
	"requirement_provenance"

#FalsificationHypothesis: {
	lens_id:      #AttackLensId
	hypothesis:   string & !=""
	why_resisted: string & !=""
}

#FalsificationBreak: {
	lens_id:            #AttackLensId
	location:           string & !=""
	counterexample:     string & !=""
	violated_invariant: string & !=""
}

#FalsificationEvidence: {
	verdict:    "pass" | "fail"
	hypotheses: [...#FalsificationHypothesis]
	breaks:     [...#FalsificationBreak]
}

#VerdictRecordAxis12: {
	checked: bool
	summary: string & !=""
}

#VerdictRecordChecklist: {
	model_checked:              bool
	tests_verified:             bool
	negative_controls_verified: bool
}

#PrVerdictRecord: {
	schema_version:           #VerdictRecordVersion
	pr_number:                int & >=1
	head_sha:                 string & =~"^[0-9a-fA-F]{40}$"
	reviewer:                 string & !=""
	reviewer_harness:         string & !=""
	verdict:                  #VerdictRecordVerdict
	pr_body_sha256:           string & =~"^[0-9a-f]{64}$"
	axis_1_2:                 #VerdictRecordAxis12
	model_evidence_checklist: #VerdictRecordChecklist
	axis_3_falsification:     #FalsificationEvidence
	unresolved_blockers:      int & >=0

	if verdict == "APPROVE" {
		unresolved_blockers: 0
		axis_1_2: checked: true
		model_evidence_checklist: {
			model_checked:              true
			tests_verified:             true
			negative_controls_verified: true
		}
		axis_3_falsification: verdict: "pass"
	}
}
