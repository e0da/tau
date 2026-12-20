package schemas

// Maturity manifest schema (#551).
// Level and confidence are strictly computed from evidence; closed definitions
// reject any manifest that attempts to hand-enter `level` or `confidence`.

#MaturityLevel: "stub" | "modeled" | "tested" | "proven"

#ComponentEvidence: close({
	id:             string & =~"^[a-z0-9][a-z0-9_-]*$"
	system:         string & =~"^[a-z0-9][a-z0-9_-]*$"
	node_path:      string & !=""
	has_model:      bool
	has_spec:       bool
	has_tests:      bool
	has_traces:     bool
	mutation_score:        int & >=0 & <=100
	ci_green_runs:         int & >=0
	evidence_fresh:        bool
	production_instances?: [...(string & !="")]
})

#MaturityManifest: close({
	system:     string & =~"^[a-z0-9][a-z0-9_-]*$"
	components: [...#ComponentEvidence]
})
