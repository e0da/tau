package schemas

// Canonical closed schemas for the tau durable knowledge & telemetry journal (e0da/tau#403, #404).
// Shared across Elixir/OTP (ex/) journal service and Python (py/) CLI/analytics clients (ADR-0002).

#Visibility: "public" | =~"^private:[a-z0-9][a-z0-9_-]*$"

#Subject: {
	visibility:  #Visibility
	repo:        string & !=""
	kind:        "issue" | "pr" | "comment" | "ci_run" | "ci_job" | "ci_step" | "verdict" | "pr_record" | "deck_state" | "ci_telemetry" | "classification_telemetry" | "gate_ladder" | "usage_metric" | "agent_mail" | "github_event" | "rollout_state"
	external_id: string & !=""
}

#JournalRecord: {
	schema_version:    "1.0.0"
	journal_seq:       int & >=1
	record_id:         string & !=""
	subject:           #Subject
	content_hash:      =~"^[0-9a-f]{64}$"
	source_updated_at: string & !=""
	observed_at:       string & !=""
	delivery_id?:      string & !=""
	payload:           {...}
}

#TelemetryRecord: {
	schema_version: "1.0.0"
	visibility:     #Visibility
	source:         "github_api" | "runner_oidc"
	run_id:         string & !=""
	repo:           string & !=""
	workflow:       string & !=""
	job:            string & !=""
	attempt:        int & >=1
	tier:           "pr" | "main" | "nightly" | "release"
	commit_sha:     =~"^[0-9a-f]{40}$"
	outcome:        "success" | "failure" | "cancelled"
	duration_ms:    int & >=0
	observed_at:    string & !=""
	content_hash:   =~"^[0-9a-f]{64}$"
}

#PinnedSubject: {
	record_id:    string & !=""
	subject:      #Subject
	content_hash: =~"^[0-9a-f]{64}$"
}

#VerdictRecord: {
	schema_version:     "1.0.0"
	verdict_id:         string & !=""
	visibility:         #Visibility
	kind:               "review" | "test" | "entailment" | "gate"
	outcome:            string & !=""
	validator_revision: string & !=""
	pinned_subjects:    [...#PinnedSubject] & [_, ...]
	observed_at:        string & !=""
}

#IngestCheckpoint: {
	stream:          string & !=""
	visibility:      #Visibility
	journal_seq:     int & >=0
	committed_at:    string & !=""
}

#OutboxEvent: {
	journal_seq:  int & >=1
	envelope_id:  string & !=""
	topic:        string & !=""
	visibility:   #Visibility
	status:       "pending" | "published"
	created_at:   string & !=""
	published_at?: string & !=""
}
