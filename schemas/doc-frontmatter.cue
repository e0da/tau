package schemas

import "strings"

// Canonical front-matter schema for governed documentation in e0da/tau.
// Keep required fields minimal (D9); optional fields are earned when meaningful.
// Kinds with their own standard (tep, adr) narrow these fields below.
// Non-empty strings use strings.MinRunes(1): `!=""` exports as `not: {const: ""}`,
// which JSON Schema code generators drop.
#DocFrontMatter: #TEP | #ADR | #OtherDoc

#OtherDoc: {
	_docFields
	kind: !="tep" & !="adr"
}

_docFields: {
	// Unique kebab-case document identifier (e.g. "adr-0001", "standard-formats").
	id: =~"^[a-z0-9]+(-[a-z0-9]+)*$"

	// Document category in the causal graph.
	kind: "adr" | "architecture" | "spec" | "model" | "standard" | "guide" | "principle" | "retro" | "tep"

	// Lifecycle state.
	status: "draft" | "proposed" | "accepted" | "shelved" | "active" | "deprecated" | "superseded" | "rejected" | "withdrawn"

	// Human-readable title.
	title: string & strings.MinRunes(1)

	// Scope of applicability (e.g. "repo", "py", "tau-core").
	applies_to?: string & strings.MinRunes(1)

	// Causal links to upstream doc IDs (e.g. model -> adr -> spec).
	depends_on?: [...(=~"^[a-z0-9]+(-[a-z0-9]+)*$")]

	// Doc IDs superseded by this document.
	supersedes?: [...(=~"^[a-z0-9]+(-[a-z0-9]+)*$")]

	// Links to verifiable evidence (tests, model runs, PRs, benchmarks).
	evidence?: [...(string & strings.MinRunes(1))]
}

// Front matter for a Tau Enhancement Proposal (docs/teps/N-slug.md).
// TEP-11 defines the process; this narrows the shared doc fields for kind "tep".
#TEP: {
	_docFields

	id:     =~"^tep-(0|[1-9][0-9]*)$"
	kind:   "tep"
	status: "active" | "draft" | "proposed" | "accepted" | "shelved" | "rejected" | "withdrawn" | "superseded"

	// Each time the problem or the idea's value was observed. The count, first and
	// last dates are the TEP's statistics; they are derived, never stored.
	occurrences?: [...#Occurrence]

	// The check that failed before the change and gates after it (test node id or
	// command). Required while accepted; promotion past "proposed" needs it.
	check?: string & strings.MinRunes(1)

	// Terms this TEP adds or changes, and the doc ids it makes stale once accepted.
	glossary?:    [...#GlossaryEntry]
	makes_stale?: [...(=~"^[a-z0-9]+(-[a-z0-9]+)*$")]

	if status == "accepted" {
		check: string & strings.MinRunes(1)
	}
	if status == "superseded" {
		superseded_by: =~"^(tep-(0|[1-9][0-9]*)|adr-[0-9]{4})$"
	}
}

#Occurrence: {
	date: =~"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
	// Link to the PR, issue, run, or note where it was seen.
	ref:   string & strings.MinRunes(1)
	note?: string & strings.MinRunes(1)
}

#GlossaryEntry: {
	term:       string & strings.MinRunes(1)
	definition: string & strings.MinRunes(1)
}

// Front matter for an Architecture Decision Record (docs/adrs/NNNN-slug.md).
// ADR-0000 defines the standard; this narrows the shared doc fields for kind "adr".
#ADR: {
	_docFields

	id:     =~"^adr-[0-9]{4}$"
	kind:   "adr"
	status: "proposed" | "accepted" | "deprecated" | "superseded"

	if status == "superseded" {
		superseded_by: =~"^adr-[0-9]{4}$"
	}
}
