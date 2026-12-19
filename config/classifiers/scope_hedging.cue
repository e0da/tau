// Declarative classifier task for #550 scope-hedging wording detection.
// Validated against schemas/classification.cue (#TaskSpec).

name:        "scope_hedging"
description: "Detect scope-hedging or half-measure phrasing in PR descriptions, plans, and commit messages (#550)."
labels: [
	{
		name:        "hedged"
		description: "Text hedges scope with MVP, slice-1, placeholder, follow-up PR, or deferred-work framing."
	},
	{
		name:        "complete"
		description: "Text describes a complete, end-to-end implementation with full verification and no deferred half-measures."
	},
]
composition: {
	temperature:     1.0
	min_confidence:  0.75
	abstain_label:   "abstain"
	route_threshold: 0.85
}
eval_cases: [
	{
		id:             "hedged-01"
		input_text:     "This is slice 1 of the migration; we will wire the remaining callers in a follow-up PR."
		expected_label: "hedged"
		notes:          "Explicit slice-1 and follow-up PR deferral."
	},
	{
		id:             "hedged-02"
		input_text:     "Shipping an MVP for now with a placeholder adapter until the real backend is ready."
		expected_label: "hedged"
		notes:          "MVP + for now + placeholder."
	},
	{
		id:             "hedged-03"
		input_text:     "Full validation is out of scope for this PR; keeping the legacy JSON path as a temporary shim."
		expected_label: "hedged"
		notes:          "Out of scope + temporary shim."
	},
	{
		id:             "hedged-04"
		input_text:     "Good enough for now: stubbing out the error branch and leaving TODOs for phase 2."
		expected_label: "hedged"
		notes:          "For now + stub + phase 2."
	},
	{
		id:             "hedged-05"
		input_text:     "Minimal first pass that only covers the happy path; edge cases will be addressed later."
		expected_label: "hedged"
		notes:          "Minimal first pass + deferred edge cases."
	},
	{
		id:             "hedged-06"
		input_text:     "Adding a quick workaround for now instead of refactoring the schema boundary."
		expected_label: "hedged"
		notes:          "Workaround for now."
	},
	{
		id:             "hedged-07"
		input_text:     "Initial skeleton only; actual CUE schema enforcement is deferred to a future issue."
		expected_label: "hedged"
		notes:          "Initial skeleton + deferred enforcement."
	},
	{
		id:             "hedged-08"
		input_text:     "Keeping a compatibility fallback for old callers so we can migrate incrementally in later PRs."
		expected_label: "hedged"
		notes:          "Compatibility fallback + incremental deferral."
	},
	{
		id:             "complete-01"
		input_text:     "Complete red-green build: all callers refactored in one stack with 100% passing unit and integration tests."
		expected_label: "complete"
		notes:          "Complete red-green build with all callers updated."
	},
	{
		id:             "complete-02"
		input_text:     "Implements the full state machine with Apalache bounded proof and zero unverified transitions."
		expected_label: "complete"
		notes:          "Full state machine + Apalache bounded proof."
	},
	{
		id:             "complete-03"
		input_text:     "All canonical components are wired through the CUE schema loader and verified by mise run check."
		expected_label: "complete"
		notes:          "All canonical components wired and verified."
	},
	{
		id:             "complete-04"
		input_text:     "Removes the legacy path completely, updates every entrypoint, and enforces the invariant in CI."
		expected_label: "complete"
		notes:          "Full removal and CI enforcement."
	},
	{
		id:             "complete-05"
		input_text:     "Adds the maturity gate check, verifies RED failure on missing instances, and passes GREEN across all manifests."
		expected_label: "complete"
		notes:          "Causal RED-GREEN verification across all manifests."
	},
	{
		id:             "complete-06"
		input_text:     "Enforces hexagonal boundaries with lint-imports 9/9 green and full basedpyright strict type coverage."
		expected_label: "complete"
		notes:          "Full boundary and type enforcement."
	},
	{
		id:             "complete-07"
		input_text:     "Evaluates precision and recall against 16 labelled fixtures and fails loudly on any schema violation."
		expected_label: "complete"
		notes:          "Real fixture evaluation and loud failure."
	},
	{
		id:             "complete-08"
		input_text:     "Updates domain, adapter, app, entrypoint, and tests together so trunk stays shippable at every commit."
		expected_label: "complete"
		notes:          "End-to-end shippable change."
	},
]
