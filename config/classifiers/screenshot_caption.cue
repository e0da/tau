// Advisory multimodal vision classifier task (#583, #577).
// Validated against schemas/classification.cue (#TaskSpec).

name:        "screenshot_caption"
description: "Verify whether a rendered UI screenshot visually matches the claims made in its accompanying caption or PR description (#577)."
kind:        "noul"
instructions: "Does the attached UI screenshot visually match the claims made in the accompanying caption?"
noul_criteria: {
	true:  "The rendered UI screenshot clearly shows the UI elements, state, or behavior described in the caption."
	false: "The caption claims UI elements, error states, or views that are absent from or contradicted by the screenshot."
}
composition: {
	temperature:     1.0
	min_confidence:  0.75
	abstain_label:   "abstain"
	route_threshold: 0.85
}
eval_cases: [
	{
		id:             "match-01-deck-header"
		input_text:     "Caption: Attention Deck dashboard header showing the live deck slot navigation bar and summary controls."
		expected_label: "yes"
		image:          "docs/assets/dashboard-demo/01-deck-slot-header.png"
		notes:          "Accurate caption for deck slot header screenshot."
	},
	{
		id:             "match-02-card-above-fold"
		input_text:     "Caption: Collapsed decision card rendered above the fold in the Attention Deck dashboard."
		expected_label: "yes"
		image:          "docs/assets/dashboard-demo/02-card-above-fold.png"
		notes:          "Accurate caption for above-the-fold card screenshot."
	},
	{
		id:             "match-03-card-expanded"
		input_text:     "Caption: Expanded decision card showing detailed context and action controls in the dashboard."
		expected_label: "yes"
		image:          "docs/assets/dashboard-demo/03-card-expanded.png"
		notes:          "Accurate caption for expanded card screenshot."
	},
	{
		id:             "match-04-card-answered-ledger"
		input_text:     "Caption: Answered decision card recorded in the dashboard ledger view."
		expected_label: "yes"
		image:          "docs/assets/dashboard-demo/04-card-answered-ledger.png"
		notes:          "Accurate caption for answered ledger screenshot."
	},
	{
		id:             "match-05-channel-my-order"
		input_text:     "Caption: Dashboard channel view filtered to the My Order queue."
		expected_label: "yes"
		image:          "docs/assets/dashboard-demo/05-channel-my-order.png"
		notes:          "Accurate caption for My Order channel screenshot."
	},
	{
		id:             "match-06-channel-recommended"
		input_text:     "Caption: Dashboard channel view showing the Recommended queue."
		expected_label: "yes"
		image:          "docs/assets/dashboard-demo/06-channel-recommended.png"
		notes:          "Accurate caption for Recommended channel screenshot."
	},
	{
		id:             "match-07-validate-all-errors"
		input_text:     "Caption: Form validation state highlighting validation error messages on the dashboard."
		expected_label: "yes"
		image:          "docs/assets/dashboard-demo/07-validate-all-errors.png"
		notes:          "Accurate caption for validation errors screenshot."
	},
	{
		id:             "mismatch-01-errors-on-header"
		input_text:     "Caption: Red form validation error banners displayed across every input field on a checkout form."
		expected_label: "no"
		image:          "docs/assets/dashboard-demo/01-deck-slot-header.png"
		notes:          "Mismatched caption claiming validation errors on the clean deck header."
	},
	{
		id:             "mismatch-02-terminal-logs-on-card"
		input_text:     "Caption: Full-screen dark terminal window tailing raw JSON server logs with no web UI."
		expected_label: "no"
		image:          "docs/assets/dashboard-demo/02-card-above-fold.png"
		notes:          "Mismatched caption claiming a terminal log window on a web card screenshot."
	},
	{
		id:             "mismatch-03-empty-404-on-expanded"
		input_text:     "Caption: Blank HTTP 404 Not Found error page with a single centered error code."
		expected_label: "no"
		image:          "docs/assets/dashboard-demo/03-card-expanded.png"
		notes:          "Mismatched caption claiming a 404 page on an expanded card."
	},
	{
		id:             "mismatch-04-login-modal-on-ledger"
		input_text:     "Caption: Username and password login modal blocking access to the application."
		expected_label: "no"
		image:          "docs/assets/dashboard-demo/04-card-answered-ledger.png"
		notes:          "Mismatched caption claiming a login modal on the answered ledger."
	},
	{
		id:             "mismatch-05-pie-chart-on-my-order"
		input_text:     "Caption: Colorful 3D pie chart comparing quarterly revenue across five regions."
		expected_label: "no"
		image:          "docs/assets/dashboard-demo/05-channel-my-order.png"
		notes:          "Mismatched caption claiming a 3D revenue pie chart on the My Order view."
	},
	{
		id:             "mismatch-06-code-diff-on-recommended"
		input_text:     "Caption: Side-by-side GitHub pull request code diff showing Python unit tests."
		expected_label: "no"
		image:          "docs/assets/dashboard-demo/06-channel-recommended.png"
		notes:          "Mismatched caption claiming a code diff on the Recommended channel view."
	},
	{
		id:             "mismatch-07-success-toast-on-errors"
		input_text:     "Caption: Green confirmation modal stating all checks passed with zero errors."
		expected_label: "no"
		image:          "docs/assets/dashboard-demo/07-validate-all-errors.png"
		notes:          "Mismatched caption claiming zero errors on the validation errors screenshot."
	},
]
