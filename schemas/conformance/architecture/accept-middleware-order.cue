package schemas

// accepts: canonical fixed middleware pipeline order (CI6, CI10)
architecture: middleware_pipeline: [
	"logical_span",
	"deadline",
	"memo",
	"read_cache",
	"single_flight",
	"batch",
	"concurrency_rate_budget",
	"retry",
	"attempt_timeout_wire_span",
	"driver",
]
