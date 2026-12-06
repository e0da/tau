package schemas

// Canonical front-matter schema for governed documentation in e0da/tau.
// Keep required fields minimal (D9); optional fields are earned when meaningful.
#DocFrontMatter: {
	// Unique kebab-case document identifier (e.g. "adr-0001", "standard-formats").
	id: =~"^[a-z0-9]+(-[a-z0-9]+)*$"

	// Document category in the causal graph.
	kind: "adr" | "spec" | "model" | "standard" | "workflow" | "principle" | "retro"

	// Lifecycle state.
	status: "draft" | "proposed" | "accepted" | "active" | "deprecated" | "superseded"

	// Human-readable title.
	title: string & !=""

	// Scope of applicability (e.g. "repo", "py", "tau-core").
	applies_to?: string & !=""

	// Causal links to upstream doc IDs (e.g. model -> adr -> spec).
	depends_on?: [...(=~"^[a-z0-9]+(-[a-z0-9]+)*$")]

	// Doc IDs superseded by this document.
	supersedes?: [...(=~"^[a-z0-9]+(-[a-z0-9]+)*$")]

	// Links to verifiable evidence (tests, model runs, PRs, benchmarks).
	evidence?: [...(string & !="")]
}
