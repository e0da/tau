package schemas

// refuses: architecture.middleware_pipeline.1: conflicting values "deadline" and "concurrency_rate_budget"
architecture: middleware_pipeline: [
	"logical_span",
	"concurrency_rate_budget",
	"deadline",
	"memo",
	"read_cache",
	"single_flight",
	"batch",
	"retry",
	"attempt_timeout_wire_span",
	"driver",
]
