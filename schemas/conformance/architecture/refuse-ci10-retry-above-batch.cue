package schemas

// refuses: architecture.middleware_pipeline.5: conflicting values "batch" and "retry"
architecture: middleware_pipeline: [
	"logical_span",
	"deadline",
	"memo",
	"read_cache",
	"single_flight",
	"retry",
	"batch",
	"concurrency_rate_budget",
	"attempt_timeout_wire_span",
	"driver",
]
