package schemas

import "strings"

// The architecture registry (TEP-4). `layers` is a TEP-2 constraint: no
// overlay changes it. `ports` and `programs` are registries: an overlay adds
// entries, and replaces a port's default driver by registering its own.
#Layer: "contracts" | "domain" | "app" | "adapters" | "composition" | "entrypoints"

// Fixed canonical middleware stages for composable async data access (CI6, CI10).
#MiddlewareStage:
	"logical_span" |
	"deadline" |
	"memo" |
	"read_cache" |
	"single_flight" |
	"batch" |
	"concurrency_rate_budget" |
	"retry" |
	"attempt_timeout_wire_span" |
	"driver"

#Architecture: {
	layers: close({[#Layer]: {
		rank: int & >=0
		may_import: [...#Layer]
		// AI1: every import points strictly down a rank, so the table has no cycle.
		_lower: [for t in may_import {layers[t].rank < rank}]
		_lower: [...true]
	}}) // AI5: closed, so no overlay adds a layer

	// tau/testing/, the `testing` extra, sits outside the layers: it may import
	// `contracts`, and nothing in the package imports it. Fixed, like the layers.
	testing: may_import: ["contracts"]

	// CI6 & CI10: fixed canonical middleware order; `retry` is permitted only
	// directly above `attempt_timeout_wire_span` -> `driver`.
	middleware_pipeline: [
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
	] & [...#MiddlewareStage]

	// TEP-4's layout table: where each thing lives, relative to the root
	// package. The checks derive every folder name from it. Fixed, like the
	// layers, and each path starts in a layer or in `testing`.
	paths: {
		port:    "contracts/{port}.py"
		driver:  "adapters/{port}/{driver}.py"
		fake:    "testing/fakes/{port}.py"
		suite:   "testing/conformance/{port}.py"
		actions:   "app"
		providers: "composition/__init__.py"
		bound:     "composition/actions.py"
	}
	_homes: [for _, path in paths {strings.SplitN(path, "/", 2)[0] & (#Layer | "testing")}]

	ports: [#Identifier]: {
		ambient: *false | true // reached through the Context, not a parameter
		formerly?: [...#Identifier] // names the port had before, so a reader of old text can follow it
		drivers: [#Identifier]: {
			// top-level modules only this driver may import: the import graph sees no deeper
			owns: [...=~"^[a-z_][a-z0-9_]*$"]
			// package data directories under the root that only this driver reads
			data: [...#Identifier]
			uses: [...or([for p, _ in ports {p}])] // AI4: other ports the composition root hands it
		}
		default: or([for d, _ in drivers {d}]) // AI2: one driver, and a registered one
	}

	// AI3: each library has exactly one owner.
	_owners: {for p, port in ports for d, driver in port.drivers for lib in driver.owns {
		(lib): "\(p)/\(d)": true
	}}
	_single: {for lib, owners in _owners {(lib): len(owners) & 1}}

	programs: [#Identifier]: {
		entrypoint: =~"^[a-z_][a-z0-9_]*\\.entrypoints\\.[a-z_]+:[a-z_]+$"
		kind:       "script" | "tool" | "service"
	}
}

architecture: #Architecture & {
	layers: {
		contracts: {rank: 0, may_import: []}
		domain: {rank: 1, may_import: ["contracts"]}
		app: {rank: 2, may_import: ["domain", "contracts"]}
		adapters: {rank: 2, may_import: ["contracts"]}
		composition: {rank: 3, may_import: ["app", "adapters", "domain", "contracts"]}
		entrypoints: {rank: 4, may_import: ["composition", "contracts"]}
	}

	ports: {
		process: {drivers: subprocess: {owns: ["subprocess"]}, default: *"subprocess" | _}
		env: {ambient: true, drivers: os: {owns: ["os"]}, default: *"os" | _}
		config: {ambient: true, drivers: file: {uses: ["env"]}, default: *"file" | _}
		recorder: {formerly: ["telemetry"], ambient: true, drivers: jsonl: {}, default: *"jsonl" | _}
		bus: {drivers: nats: {owns: ["nats"]}, default: *"nats" | _}
		bus_server: {drivers: nats: {}, default: *"nats" | _}
		terminal: {drivers: rex: {uses: ["process"]}, default: *"rex" | _}
		browser: {drivers: cdp: {owns: ["httpx", "websockets"], uses: ["process"]}, default: *"cdp" | _}
		chatgpt: {drivers: web: {uses: ["browser"]}, default: *"web" | _}
		archive: {formerly: ["bundle"], drivers: fs: {}, default: *"fs" | _}
		doc_store: {formerly: ["docs"], drivers: fs: {uses: ["process"]}, default: *"fs" | _}
		forge: {drivers: gh: {uses: ["process"]}, default: *"gh" | _}
		git: {drivers: cli: {uses: ["process"]}, default: *"cli" | _}
		peel_git: {drivers: cli: {uses: ["process"]}, default: *"cli" | _}
		quota_source: {drivers: local: {}, default: *"local" | _}
		usage_store: {
			drivers: {jsonl: {owns: ["fcntl"]}, journal: {}}
			default: *"jsonl" | _
		}
		mail_store: {
			drivers: {fs: {}, journal: {}}
			default: *"fs" | _
		}
		harness: {
			drivers: {claude: {}, codex: {}, antigravity: {}}
			default: *"claude" | _
		}
		build: {drivers: uv: {uses: ["process"]}, default: *"uv" | _}
		template: {formerly: ["templates"], drivers: package: {owns: ["importlib"], data: ["templates"]}, default: *"package" | _}
		schema_engine: {formerly: ["registry"], drivers: cue: {uses: ["process"]}, default: *"cue" | _}
		source_tree: {drivers: fs: {}, default: *"fs" | _}
		import_graph: {drivers: grimp: {owns: ["grimp"]}, default: *"grimp" | _}
		classification_telemetry: {
			drivers: {fs: {uses: ["process"]}, journal: {}}
			default: *"fs" | _
		}
		stack: {drivers: gh_stack: {uses: ["process"]}, default: *"gh_stack" | _}
		system_model: {drivers: repo_extractor: {uses: ["process"]}, default: *"repo_extractor" | _}
		devserver: {drivers: http: {}, default: *"http" | _}
		gate_runner: {drivers: local: {uses: ["process"]}, default: *"local" | _}
	}

	programs: {
		tau: {entrypoint: "tau.entrypoints.cli:main", kind: "tool"}
		chatgpt_export: {entrypoint: "tau.entrypoints.chatgpt_export:main", kind: "tool"}
		git_peel: {entrypoint: "tau.entrypoints.git_peel:main", kind: "script"}
	}
}
