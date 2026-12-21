package schemas

import "list"

// Intent-Based Capability Driver Ladder & Managed Browser Seats contract (e0da/tau#667).
//
// Models external web/API capabilities as ordered execution ladders from least to most
// intrusive, paired with ring-isolated managed browser seats and least-intrusive keep-alive
// strategies. Keeps all private domain/host/ring identifiers out of public tau (overlays
// extend concrete ladders and seats).

// ---------------------------------------------------------------------------
// 1. Execution Driver Tiers & Keep-Alive Strategy Library
// ---------------------------------------------------------------------------

// Ordered least -> most intrusive execution driver kinds.
#DriverKind:
	"native_api" |
		"cli" |
		"managed_browser" |
		"human_vnc"

#DriverKindRank: {
	native_api:      0
	cli:             1
	managed_browser: 2
	human_vnc:       3
}

// Ordered least -> most intrusive session keep-alive strategies.
#KeepAliveKind:
	"none" |
		"token_refresh" |
		"lightweight_ping" |
		"session_cookie_probe" |
		"human_reauth"

#KeepAliveKindRank: {
	none:                 0
	token_refresh:        1
	lightweight_ping:     2
	session_cookie_probe: 3
	human_reauth:         4
}

#RingId: =~"^[a-z][a-z0-9_:-]*$"

#CapabilityId: =~"^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$"

#SeatId: =~"^[a-z][a-z0-9_.-]*$"

// ---------------------------------------------------------------------------
// 2. Managed Browser Seats & VNC Escalation Policy
// ---------------------------------------------------------------------------

// Human-in-the-loop VNC escalation policy for login/2FA/CAPTCHA.
// Compile-time invariant: anti-bot/auth bypass is always forbidden.
#VncEscalationPolicy: close({
	enabled:              bool
	vnc_endpoint?:        string & =~"^vncs?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9._/?=&%-]*)?$"
	max_wait_seconds:     *900 | (int & >0 & <=7200)
	pause_queued_intents: *true | bool
	bypass_anti_bot:      false

	if enabled == true {
		vnc_endpoint!:        string & =~"^vncs?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9._/?=&%-]*)?$"
		pause_queued_intents: true
	}
})

// Single-ring, profile-isolated managed browser seat with exclusive lease locking.
#BrowserSeatSpec: close({
	seat_id:           #SeatId
	ring:              #RingId
	principal:         string & =~"\\S"
	site_domain:       =~"^[a-z0-9][a-z0-9.-]*\\.[a-z]{2,}$"
	isolated_profile:  true
	idle_ttl_seconds:  int & >0 & <=86400
	lease_ttl_seconds: int & >0 & <=3600
	max_concurrency:   1
	keep_alive:        #KeepAliveKind
	vnc_escalation:    #VncEscalationPolicy

	_lease_within_idle: true & (lease_ttl_seconds <= idle_ttl_seconds)

	if keep_alive == "human_reauth" {
		vnc_escalation: enabled: true
	}
})

// ---------------------------------------------------------------------------
// 3. Capability Driver & Ordered Driver Ladder
// ---------------------------------------------------------------------------

#CapabilityDriver: close({
	id:          =~"^[a-z][a-z0-9_.-]*$"
	kind:        #DriverKind
	ring:        #RingId
	keep_alive:  #KeepAliveKind
	seat_id?:    #SeatId
	description: string & =~"\\S"
	enabled:     *true | bool

	if kind == "managed_browser" {
		seat_id!: #SeatId
	}
	if kind == "native_api" || kind == "cli" {
		keep_alive: "none" | "token_refresh" | "lightweight_ping" | "human_reauth"
	}
})

// Ordered least-intrusive fallback ladder scoped to a single trust ring.
// Compile-time invariants:
//   1. Cross-ring escalation is statically forbidden (allow_cross_ring_escalation: false).
//   2. Every driver and every browser seat must bind to the ladder's exact ring.
//   3. Drivers must be ordered from least to most intrusive (#DriverKindRank monotonic).
//   4. Driver IDs are unique within a ladder.
//   5. Any driver referencing seat_id must reference a declared seat in this ladder's ring.
#CapabilityLadder: close({
	capability_id:               #CapabilityId
	ring:                        #RingId
	description:                 string & =~"\\S"
	allow_cross_ring_escalation: false
	drivers:                     [#CapabilityDriver, ...#CapabilityDriver]
	seats:                       {[string]~(ID,_): #BrowserSeatSpec & {seat_id: ID}}

	_unique_driver_ids: [for d in drivers {d.id}] & list.UniqueItems()
	_driver_ring_checks: [for d in drivers {d.ring & ring}]
	_seat_ring_checks: [for _, s in seats {s.ring & ring}]
	_ordering_checks: [
		for i, d in drivers if i > 0 {
			true & (#DriverKindRank[drivers[i-1].kind] <= #DriverKindRank[d.kind])
		},
	]
	_declared_seats: [for k, _ in seats {k}]
	_seat_ref_checks: [
		for d in drivers if d.seat_id != _|_ {
			true & list.Contains(_declared_seats, d.seat_id)
		},
	]
})

#CapabilityLadderCatalog: close({
	ladders: {[string]~(ID,_): #CapabilityLadder & {capability_id: ID}}
})

// Canonical public baseline capability ladders (overlays extend with ring-specific entries).
capability_ladders: #CapabilityLadderCatalog & {
	ladders: {
		"github.pr.arm_automerge": {
			capability_id: "github.pr.arm_automerge"
			ring:          "public"
			description:   "Arm auto-merge on a GitHub pull request using native API first, then CLI fallback."
			drivers: [
				{
					id:          "github_graphql_api"
					kind:        "native_api"
					ring:        "public"
					keep_alive:  "token_refresh"
					description: "Deterministic GitHub GraphQL mutation with short-lived installation token."
				},
				{
					id:          "gh_cli"
					kind:        "cli"
					ring:        "public"
					keep_alive:  "token_refresh"
					description: "Fallback to gh pr merge --auto when GraphQL wrapper is unavailable."
				},
			]
			seats: {}
		}
		"web.session.probe": {
			capability_id: "web.session.probe"
			ring:          "public"
			description:   "Example managed browser capability with least-intrusive keep-alive and VNC re-auth escalation."
			drivers: [
				{
					id:          "example_browser_cdp"
					kind:        "managed_browser"
					ring:        "public"
					keep_alive:  "session_cookie_probe"
					seat_id:     "public_example_seat"
					description: "Deterministic ARIA-snapshot browser automation against a leased isolated profile."
				},
				{
					id:          "example_human_vnc"
					kind:        "human_vnc"
					ring:        "public"
					keep_alive:  "human_reauth"
					seat_id:     "public_example_seat"
					description: "Pause intent and surface VNC link for maintainer login/2FA/CAPTCHA."
				},
			]
			seats: {
				public_example_seat: {
					seat_id:           "public_example_seat"
					ring:              "public"
					principal:         "public_agent"
					site_domain:       "example.org"
					isolated_profile:  true
					idle_ttl_seconds:  3600
					lease_ttl_seconds: 300
					max_concurrency:   1
					keep_alive:        "session_cookie_probe"
					vnc_escalation: {
						enabled:              true
						vnc_endpoint:         "vncs://127.0.0.1:5901"
						max_wait_seconds:     900
						pause_queued_intents: true
						bypass_anti_bot:      false
					}
				}
			}
		}
	}
}
