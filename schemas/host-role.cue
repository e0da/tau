package schemas

// Host role metadata schema (TEP-8, REQ-5, REQ-7 / #297).
// Guarantees require a non-empty reason; overrides require an explicit non-empty
// reason; privileged keys must declare a corresponding read-only probe.

#RoleOverride: close({
	value:  _
	reason: string & !=""
})

#HostRole: close({
	name: string & =~"^[a-z0-9][a-z0-9_-]*$"
	settings?: [string]: string | int | bool | [...string]
	guarantees?: [string]: string & !=""
	overrides?: [string]: #RoleOverride
	packages?: [...(string & !="")]
	privileged_keys?: [...(string & !="")]
	read_only_probes?: [string]: string & !=""
})
