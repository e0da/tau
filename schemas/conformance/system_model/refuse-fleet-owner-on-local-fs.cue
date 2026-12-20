package schemas

// Negative conformance fixture: a fleet-scoped owner store MUST NOT be hosted on backing.local_fs.
_invalid_fleet_owner: #SystemModel & {
	processes: {
		"process.tau_cli": {
			workspace: "py"
			kind:      "invocation"
			bound_to:  ["py/tau/entrypoints/cli.py"]
		}
	}
	backing_services: {
		"backing.local_fs": {
			kind:        "filesystem"
			description: "Local filesystem"
		}
	}
	stores: {
		"store.bad_fleet_store": {
			role:          "owner"
			scope:         "fleet"
			hosted_by:     "backing.local_fs"
			owner_process: "process.tau_cli"
			bound_to:      ["py/tau/adapters/deck_fs.py"]
			intent_owner:  "maintainer"
		}
	}
	surfaces: {}
	assumptions: {}
	claims: {}
}
