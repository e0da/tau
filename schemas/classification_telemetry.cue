// Closed schemas for cache_scope-isolated classification telemetry, outcomes, and config (#596).

#TelemetryCacheScope: "public" | =~"^private:[a-z0-9][a-z0-9_-]*$" | "principal"

#ClassificationTelemetryConfig: close({
	default_cache_scope:      #TelemetryCacheScope | *"public"
	min_calibration_samples:  int & >=20 | *20
	drift_agreement_floor:    number & >=0 & <=1 | *0.85
	drift_abstention_delta_max: number & >=0 & <=1 | *0.15
	enabled:                  bool | *true
})

#ClassificationRecord: close({
	record_id:      string & =~"^.+$"
	recorded_at:    string & =~"^.+$"
	content_hash:   string & =~"^.+$"
	artifact_ref:   string
	task_name:      string & =~"^.+$"
	question_kind:  "noul" | "choice" | "score"
	model:          string
	model_version:  string
	server_build:   string
	debias:         int & >=1 | *1
	probabilities:  {[string]: number & >=0 & <=1}
	p_yes?:         number & >=0 & <=1
	expected_score?: number & >=0
	predicted_label: string
	raw_label:       string
	confidence:      number & >=0 & <=1
	abstained:       bool
	route:           string
	route_reasons:   [...string]
	latency_ms:      number & >=0
	cache_scope:     #TelemetryCacheScope
	pr_head_sha?:    string
	file_path?:      string
})

#OutcomeSource: "github_review" | "github_post_review_diff" | "github_test_check" | "manual_correction" | "post_review_blocker_fix" | "post_merge_fix_or_revert" | "linked_miss_issue"

#ReworkProvenanceTier: "linked_miss_issue" | "post_review_blocker_fix" | "post_merge_fix_or_revert" | "clean_matured"

#OutcomeRecord: close({
	outcome_id:     string & =~"^.+$"
	recorded_at:    string & =~"^.+$"
	content_hash:   string
	artifact_ref:   string
	task_name:      string & =~"^.+$"
	observed_label: string & =~"^.+$"
	source:         #OutcomeSource
	provenance:     string & =~"^.+$"
	cache_scope:    #TelemetryCacheScope
	pr_head_sha?:   string
	file_path?:     string
})
