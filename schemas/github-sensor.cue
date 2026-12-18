package schemas

import "time"

// A repo's visibility. Closed and required: an event whose visibility is unknown
// fails validation, so it is refused rather than routed to a public topic
// (model-0009 invariant 5).
#SensorVisibility: "private" | "public"

// What changed on GitHub. Issues come only from the reconcile; pull requests also
// from `gh event listen` wake-ups.
#SensorKind: "pull_request" | "issue"

// The `data` of one bus message the GitHub sensor publishes. The message's CloudEvent
// envelope carries its `message` id, time and trace (causation, correlation), so they
// are not repeated here. Its resource noun and event word are registered in
// vocabulary.cue by the vocabulary owner (provisional). A pointer, not a copy: the
// reader fetches `api_url`. The (repo, kind, number, version) tuple is the dedupe
// key (model-0009 invariant 2), never the message id.
#SensorChange: close({
	repo:       =~"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$"
	visibility: #SensorVisibility
	kind:       #SensorKind
	number:     int & >0
	// What the change is: a pull request's head SHA, or an issue's updated_at.
	version: string & !=""
	// GitHub's updated_at for the object: the order that "newest wins" uses
	// (invariant 3), since a head SHA has no order.
	updated_at: time.Time
	api_url:    =~"^https://api\\.github\\.com/"
	observed:   "event" | "reconcile"
})
