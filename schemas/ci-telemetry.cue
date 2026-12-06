package schemas

// Canonical public-safe CI telemetry event schema (D4).
// Emitted as JSONL workflow artifacts and queried locally via `mise run ci:stats`.
#CITelemetryEvent: {
	schema_version: "1.0.0"
	run_id:         string & !=""
	repo:           string & !=""
	workflow:       string & !=""
	job:            string & !=""
	tier:           "pr" | "main" | "nightly" | "release"
	commit_sha:     =~"^[0-9a-f]{40}$"
	outcome:        "success" | "failure" | "cancelled"
	duration_ms:    int & >=0
	timestamp:      string & !=""
}
