package schemas

// The vocabulary registry (TEP-3), structured as a W3C SKOS concept-first schema.
// Every section is a TEP-2 registry: an overlay adds entries and never changes one,
// which CUE enforces by unification.
#Word:           =~"^[a-z]+$"
#Identifier:     =~"^[a-z][a-z0-9]*(_[a-z0-9]+)*$"
#BoundedContext: *"control_plane" | "external_adapter"

#Forbidden: {
	pattern: string & !="" // a regular expression over prose
	use:     string & !=""
}

_entry: {
	pref_label:      string & !=""
	definition:      string & !=""
	source:          [string, ...string]  // the standard it follows, or the doc that coined it
	alt_labels?:     [...(string & !="")] // allowed non-preferred synonyms or qualifiers
	hidden_labels?:  [...(string & !="")] // former/retired labels; each feeds the glossary lint
	history_note?:   [...(string & !="")] // provenance for additions, refinements, or renames
	exact_match?:    [...(string & !="")] // DDD context-map exact matches
	close_match?:    [...(string & !="")] // DDD context-map close matches
	bounded_context: #BoundedContext
	never?:          [...#Forbidden]      // other senses this word must not take

	_labels: {
		(pref_label): "pref"
		if alt_labels != _|_ for l in alt_labels {(l): "alt"}
		if hidden_labels != _|_ for l in hidden_labels {(l): "hidden"}
	}
}

#Primitive: {
	_entry
	plural?: string // when not <word>s
}

#Term: {
	_entry
	head:  string // its primitive, or "domain" for a domain noun
	group: string // its GLOSSARY.md section, a registered group
}

#Verb: {
	kind:      "standard" | "registered"
	semantics: string & !=""
}

#Resource: {
	parent?: string // its namespace: a top-level resource
	plural?: string // required when <name>s is not its plural
}

#Vocabulary: {
	primitives: [#Word]: #Primitive
	groups: [string]:    {intro?: string & !=""} // GLOSSARY.md's sections, in order
	terms: [#Identifier]: #Term & {
		head:  "domain" | or([for p, _ in primitives {p}])
		group: or([for g, _ in groups {g}])
	}
	verbs: [#Identifier]:             #Verb
	resources: [#Identifier]:         #Resource & {parent?: or([for r, _ in resources {r}])}
	events: [#Identifier]:            {semantics: string & !=""}
	initialisms: [string]:            {expands: string & !=""}
	id_prefixes: [#Identifier]~(P,_): {names: P & or([for r, _ in resources {r}])} // C4: the noun

	_pref_labels: {
		for id, p in primitives if p.bounded_context == "control_plane" {(p.pref_label): id}
		for id, t in terms if t.bounded_context == "control_plane" {(t.pref_label): id}
	}

	for n, r in resources {
		if n =~ "(s|x|z|ch|sh|y)$" {resources: (n): plural!: string}
		if r.parent != _|_ {resources: (r.parent): parent?: _|_} // one level deep
	}
	for e, _ in events {resources: (e)?: _|_} // no event word is a resource noun
	_collections: {for n, r in resources { // each collection names one resource
		if r.plural != _|_ {(r.plural): n}
		if r.plural == _|_ {"\(n)s": n}
	}}
}

vocabulary: #Vocabulary & {
	primitives: {
		record: {
			pref_label: "record"
			definition: "One typed, immutable entry with an id and a time. It is appended, never edited; a change is a new record that supersedes it."
			source:     ["Event sourcing", "W3C PROV entities"]
		}
		log: {
			pref_label: "log"
			definition: "An append-only, time-ordered sequence of records of one kind. Every log exports as JSONL."
			source:     ["Kreps, The Log (2013)"]
			never:      [{pattern: "(?<!trigger )(?<!gate )\\brun logs?\\b", use: "trigger run log or gate run log"}]
		}
		id: {
			pref_label: "id"
			definition: "A TypeID: `<prefix>_<UUIDv7>`. The prefix is the full noun of what the id names, registered in `schemas/vocabulary.cue`."
			source:     ["TypeID spec v0.3", "RFC 9562"]
		}
		digest: {
			pref_label: "digest"
			definition: "The hash of exact bytes. It names content, not a location."
			source:     ["OCI image spec", "in-toto"]
		}
		key: {
			pref_label: "key"
			definition: "A name that addresses one value in a store or cache, such as the tracked-state key `pr.73.review`."
			source:     ["Key-value stores", "Bazel action key"]
		}
		subject: {
			pref_label: "subject"
			definition: "What a record or verdict is about."
			source:     ["RDF triple subject"]
			never:      [{pattern: "\\bNATS subjects?\\b", use: "the NATS sense stays inside adapters/bus/nats.py (C9); elsewhere say topic"}]
		}
		verdict: {
			pref_label: "verdict"
			definition: "The outcome of judging a subject: one value from a closed set that belongs to the kind of judging. Always qualified by that kind: review verdict, test verdict, entailment verdict."
			source:     ["NLI labels", "test verdicts"]
			never:      [{pattern: "\\b(review )?receipts?\\b", use: "review (GitHub keeps it); a judged result outside a pull request is a verdict record"}]
		}
		store: {
			pref_label:   "store"
			definition:   "A durable place where records or values live, hosted by a backing service or host. Takes an explicit OntoClean role: `owner` (authority), `mirror` (replicated copy with a freshness rule), `cache` (discardable derived copy), or `outbox` (staged outbound buffer)."
			source:       ["Data store", "Guarino & Welty, OntoClean", "e0da/tau#651"]
			history_note: ["Added OntoClean roles (owner, mirror, cache, outbox) in v2 (#651)."]
		}
		cache: {
			pref_label: "cache"
			definition: "Values derived from a source and reused while their key is unchanged. Discardable; never the only copy."
			source:     ["Bazel action cache"]
		}
		source: {
			pref_label: "source"
			definition: "What a derived thing is taken from: the code a build compiles, the store a cache copies, the document a quote cites. Kept with its digests, so the derivation can be checked."
			source:     ["Build and archival usage"]
		}
		pin: {
			pref_label: "pin"
			definition: "A reference fixed to one exact version: a commit, or a tool's exact version. A tag only names a pin; a pin bump moves one."
			source:     ["Lockfiles", "TEP-2"]
		}
		sync: {
			pref_label: "sync"
			definition: "Make a target match its source, idempotently. `--check` reports drift without writing."
			source:     ["Kubernetes reconcile loop"]
		}
		run: {
			pref_label: "run"
			definition: "One execution of a named unit of work, always named by its unit: trigger run, gate run."
			source:     ["GitHub Actions workflow run"]
			never:      [{pattern: "\\btier run\\b", use: "gate run"}, {pattern: "\\brun_[0-9a-z]{26}\\b", use: "the trigger_run TypeID prefix"}]
		}
		check: {
			pref_label: "check"
			definition: "A read-only validation that ends in pass or fail, with a report."
			source:     ["tau verb check"]
		}
		gate: {
			pref_label: "gate"
			definition: "A check that blocks a transition (commit, push, ready, merge) until it passes."
			source:     ["Quality gate"]
		}
		tier: {
			pref_label: "tier"
			definition: "A class with defined criteria. CI tiers classify gate timing and budget (TEP-1), and verification tiers classify properties."
			source:     ["CI presubmit, postsubmit, nightly and release stages", "TEP-1"]
			never:      [{pattern: "\\bconfig tiers?\\b", use: "config level"}, {pattern: "\\b(complexity|package) tiers?\\b", use: "package kind"}]
		}
		owner: {
			pref_label: "owner"
			definition: "The one party accountable for a named thing, always written with that thing: guarantee owner, namespace owner."
			source:     ["RACI accountable"]
			never:      [{pattern: "\\bhuman owner\\b", use: "maintainer"}]
		}
		miss: {
			pref_label: "miss"
			definition: "An escaped defect: a defect a later check or a person caught that an earlier gate should have. Its fix is a corrective action."
			source:     ["QA escaped defect", "ISO 9001 §10.2"]
			plural:     "misses"
		}
		resource: {
			pref_label: "resource"
			definition: "A singular domain noun with its own lifecycle (`conversation`, `subscription`, `state`), registered once across tau and every overlay. One module per resource in `app/`."
			source:     ["Google AIP-121", "Google AIP-122"]
		}
		verb: {
			pref_label: "verb"
			definition: "The action on a resource, drawn only from the verb registry."
			source:     ["Google AIP-131 to AIP-136"]
		}
		namespace: {
			pref_label: "namespace"
			definition: "The parent resource of a child resource (AIP-122), one level deep: `app/<namespace>/<resource>.py`. Never called a domain."
			source:     ["Google AIP-122"]
		}
		registry: {
			pref_label: "registry"
			definition: "A CUE map of named entries that grows only by new entries under an owned name (TEP-2); an existing entry never changes."
			source:     ["CUE", "TEP-2"]
			plural:     "registries"
		}
		model: {
			pref_label:   "model"
			definition:   "A checked formal representation of a system slice; always qualified by kind per C7 (`behavioral model`, `structural model`, `data model`, `UI model`, `assurance model`), composed into a `system model`. Never an LLM (say LLM)."
			source:       ["guide-model-to-ship", "e0da/tau#651"]
			history_note: ["Promoted from term to qualified primitive in v2 (#651)."]
			never:        [{pattern: "(?i)\\b(LLM|foundation) models?\\b", use: "LLM"}, {pattern: "(?i)\\b(hand-written|standalone) Z3 (proofs?|models?|tests?)\\b", use: "Quint models or targeted Lean proofs"}]
		}
	}
	groups: {
		"Architecture (hexagonal)":           {intro: "Create only the layer directories a package actually uses (a pure library omits `entrypoints/`; a `script` uses no layer directories)."}
		"API model":                          {}
		"Vocabulary":                         {}
		"Operating environment":              {}
		"Bus participants":                   {intro: "The bus is tau's cross-machine publish/subscribe system for agents and services (ADR-0006, model-0007, `docs/specs/bus.md`). Its sections run from the bottom up: who takes part, how messages move, what is built on messages, then how agents notice. NATS words live only in the transport section and in `tau.adapters.bus.nats`."}
		"Bus messages":                       {}
		"Bus tracked state":                  {}
		"Bus reactions":                      {}
		"Agent attention":                    {}
		"Bus transport (NATS, adapter-only)": {}
		"Agent mail":                         {}
		"Repository and delivery":            {}
		"Process, modeling and verification": {}
		"Classification and telemetry":       {}
		"UI and design system":               {}
	}
	terms: {
		layer: {
			pref_label:   "Layer"
			definition:   "One of TEP-4's six hexagonal code layers: `contracts`, `domain`, `app`, `adapters`, `composition` and `entrypoints`. Never a pull request (see Stacked PR), an overlay tier (see Ring), a model zoom level (see Level of detail), a TEP-12 STPA role (`process model`, `sensor`, `controller`, `actuator`, `adaptation`, `governor`), or a config level."
			source:       ["tep-4", "e0da/tau#651"]
			history_note: ["Clarified in v2 (#651): restricted to TEP-4 code layers; TEP-12 uses STPA roles, overlays use Ring, models use Level of detail."]
			never:        [{pattern: "\\bconfig layers?\\b", use: "config level"}, {pattern: "\\bmax_layer_lines\\b", use: "max_pr_lines"}]
			head:         "domain"
			group:        "Architecture (hexagonal)"
		}
		contracts_dir: {
			pref_label: "contracts/"
			definition: "The `contracts` layer: ports (Protocols), boundary types generated from CUE, error kinds and the Scope accessors. It imports nothing in tau."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		domain_dir: {
			pref_label: "domain/"
			definition: "The `domain` layer: pure, synchronous logic over contract types, with no framework or raw IO imports and no exception swallowing. It imports `contracts`."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		app_dir: {
			pref_label: "app/"
			definition: "The `app` layer: actions, `[<namespace>.]<resource>.<verb>`, each taking the ports it needs as keyword-only parameters. No CLI, HTTP or UI formatting, and no `input()` or `print()`. It imports `domain` and `contracts`."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		adapters_dir: {
			pref_label: "adapters/"
			definition: "The `adapters` layer, the hexagon's driven adapters: how tau calls out. One folder per port and one driver file each, `adapters/<port>/<driver>.py`. A driver imports `contracts` and the libraries it owns, and decides nothing."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		entrypoints_dir: {
			pref_label: "entrypoints/"
			definition: "The `entrypoints` layer, the hexagon's driving adapters: how the outside calls in (CLI, harness hooks, git hooks, control socket, HTTP, MCP). Each parses input, calls the composition root's bound actions, renders output and maps errors to exit codes. It imports `composition` and `contracts`."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		composition_root: {
			pref_label:    "Composition root"
			definition:    "`tau.composition`, the `composition` layer: the one package that picks a driver for each port, loads config into the Scope, and binds the drivers into the actions. Nothing else imports `adapters/`."
			source:        ["tep-4"]
			hidden_labels: ["tau.bootstrap", "tau/bootstrap", "bootstrap layer", "bootstrap:render", "import bootstrap"]
			head:          "domain"
			group:         "Architecture (hexagonal)"
		}
		port: {
			pref_label: "Port"
			definition: "A `contracts/` Protocol naming one capability `app/` needs from the outside world (`Terminal`, `Bus`, `Git`). Its payload types are generated from its CUE schema."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		driver: {
			pref_label: "Driver"
			definition: "One adapter implementing one port, at `adapters/<port>/<driver>.py`, named for its technology (`rex`, `nats`, `gh`). It imports `contracts/` and the libraries it owns, and decides nothing."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		conformance_suite: {
			pref_label:    "Conformance suite"
			definition:    "The checks every driver of a port and its fake must pass: `class <Port>Conformance` in `tau/testing/conformance/<port>.py`, run by one `Test<Driver><Port>` subclass per driver and by `TestFake<Port>`. An overlay runs tau's suite against its own driver (TEP-1 OV2). *Contract* names only the `contracts` layer."
			source:        ["tep-4", "tep-1"]
			hidden_labels: ["contract suite", "contract suites", "contract test", "contract tests", "tau.testing.contracts", "testing/contracts"]
			head:          "check"
			group:         "Architecture (hexagonal)"
		}
		tau_dev: {
			pref_label:    "tau_dev"
			definition:    "The Python package beside `tau` that holds tau's own development tools: the architecture model's contract and layout checks, their burn-down report and the composition renderer. Nothing in `tau` imports it."
			source:        ["tep-4"]
			hidden_labels: ["tau_lint"]
			head:          "domain"
			group:         "Architecture (hexagonal)"
		}
		architecture_registry: {
			pref_label: "Architecture registry"
			definition: "`schemas/architecture.cue`: the layers and who may import whom, the ports and their drivers, the libraries each driver owns, and the programs. import-linter, CUE and the architecture tests all read it."
			source:     ["tep-4"]
			head:       "registry"
			group:      "Architecture (hexagonal)"
		}
		owned_library: {
			pref_label: "Owned library"
			definition: "A third-party or raw-IO module (`nats`, `httpx`, `os`) that exactly one driver may import."
			source:     ["tep-4"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		boundary: {
			pref_label: "Boundary"
			definition: "Enforced seam between layers or packages verified by import-fencing linters (`import-linter`, `boundary`, `dependency-cruiser`) or compiler visibility (`pub(crate)`)."
			source:     ["adr-0003"]
			head:       "domain"
			group:      "Architecture (hexagonal)"
		}
		trust_boundary: {
			pref_label:   "Trust boundary"
			alt_labels:   ["Authority domain"]
			definition:   "A credential, write-authority, harness-policy, and RLS tenant isolation boundary — and the edge where untrusted input enters a system and is parsed once into strict domain types. Distinct from `Ring` (overlay inheritance tier); zero cross-boundary GitHub writes are permitted, including code reviews."
			source:       ["standard-defensive-code", "e0da/tau#665"]
			history_note: ["Expanded in v2.1 (#665) to include credential, write-authority, harness-policy, and RLS tenant isolation, distinct from overlay Ring tiers."]
			head:         "domain"
			group:        "Architecture (hexagonal)"
		}
		context: {
			pref_label:   "Scope"
			definition:   "Cascading ambient state (env, config, channel and flags, telemetry, IO sinks) that a call subtree inherits and can override through `scope(...)`."
			source:       ["adr-0003", "e0da/tau#651"]
			history_note: ["Renamed from Context to Scope in v2 (#651) to avoid collision with LLM context windows and C4 system context views."]
			head:         "domain"
			group:        "Architecture (hexagonal)"
		}
		action: {
			pref_label: "Action"
			definition: "One `[<namespace>.]<resource>.<verb>` function in `app/`: the unit every control surface calls."
			source:     ["standard-api-and-entrypoints"]
			head:       "domain"
			group:      "API model"
		}
		partial_update: {
			pref_label: "Partial update"
			definition: "`update` changes only what the caller names, as a JSON Merge Patch applied to the freshly read value inside a compare-and-set loop. A non-object patch replaces the value; `null` deletes a field."
			source:     ["Google AIP-134", "RFC 7396"]
			head:       "domain"
			group:      "API model"
		}
		log_query: {
			pref_label: "Log query"
			definition: "The one way to select from any log, shared by every `export`: a span (`since`/`until` times, or `after`/`through` entry ids), a topic pattern, a trace (every entry in one trace), and an optional `jq` expression."
			source:     ["standard-api-and-entrypoints"]
			head:       "domain"
			group:      "API model"
		}
		trace: {
			pref_label: "Trace"
			definition: "W3C Trace Context (`traceparent`), carried by every message as the CloudEvents distributed-tracing extension and read and written only through OpenTelemetry's propagator. Every reply and trigger run continues its cause's trace."
			source:     ["W3C Trace Context", "CloudEvents distributed tracing extension"]
			head:       "domain"
			group:      "API model"
		}
		jsonl: {
			pref_label: "JSONL"
			definition: "JSON Lines: one JSON object per line, UTF-8, newline-terminated. The one format for streams and exported logs; each line carries a schema version (`v`)."
			source:     ["JSON Lines"]
			head:       "domain"
			group:      "API model"
		}
		error_kind: {
			pref_label: "Error kind"
			definition: "One of the `contracts/` error bases in the exit-code table of [api-and-entrypoints.md](docs/standards/api-and-entrypoints.md#error-kinds-and-exit-codes). Every raised error belongs to exactly one."
			source:     ["standard-api-and-entrypoints"]
			head:       "domain"
			group:      "API model"
		}
		exit_code: {
			pref_label: "Exit code"
			definition: "The process status an entrypoint returns for an error kind. One table for all of tau, in [api-and-entrypoints.md](docs/standards/api-and-entrypoints.md#error-kinds-and-exit-codes)."
			source:     ["standard-api-and-entrypoints"]
			head:       "domain"
			group:      "API model"
		}
		primitive: {
			pref_label: "Primitive"
			definition: "One of the words every other term is built from. A term is a primitive, a qualifier plus a primitive, or a domain noun. The primitives are registered in `schemas/vocabulary.cue`."
			source:     ["tep-3"]
			head:       "domain"
			group:      "Vocabulary"
		}
		head_noun: {
			pref_label: "Head noun"
			definition: "A term's last word: the primitive it is. A term inherits its head noun's definition and rules (C1)."
			source:     ["tep-3"]
			head:       "domain"
			group:      "Vocabulary"
		}
		derivation: {
			pref_label: "Derivation"
			definition: "The fixed mapping from a resource noun to every name derived from it: module, action, CLI, TypeID prefix, CUE definition, CloudEvent type, topic, collection, message (C4)."
			source:     ["tep-3"]
			head:       "domain"
			group:      "Vocabulary"
		}
		event_word: {
			pref_label: "Event word"
			definition: "A registered past participle naming what happened to a resource (`created`, `updated`, `deleted`, `changed`). The last segment of a CloudEvent type. No event word is a resource noun."
			source:     ["tep-3", "CloudEvents"]
			head:       "domain"
			group:      "Vocabulary"
		}
		package_kind: {
			pref_label:   "Package kind"
			definition:   "A package's shape: `script` (flat POSIX or single file), `tool` (library and CLI) or `service` (long-running app with control plane, telemetry and channels)."
			source:       ["tep-3"]
			history_note: ["Bare `archetype` was retired for package kinds; order-free CUE policy archetypes (`schemas/policy_algebra.cue`) and ordered state archetypes are distinct qualified concepts."]
			head:         "domain"
			group:        "Operating environment"
		}
		process: {
			pref_label:   "Process"
			definition:   "A deployed or running execution of a package or command, classified by kind: `invocation` (one-shot run), `daemon` (host-supervised background worker), or `service` (long-running app with a control plane)."
			source:       ["e0da/tau#651"]
			history_note: ["Added in v2 (#651) for running executions when Runtime was retired as the language-directory noun."]
			head:         "domain"
			group:        "Operating environment"
		}
		env: {
			pref_label: "Env"
			definition: "Sole import-fenced adapter allowed to read raw process environment variables."
			source:     ["adr-0003"]
			head:       "domain"
			group:      "Operating environment"
		}
		config: {
			pref_label: "Config"
			definition: "Synchronous, typed, hierarchical configuration queried by path with explicit precedence across config levels."
			source:     ["model-0004-config-precedence"]
			head:       "domain"
			group:      "Operating environment"
		}
		config_level: {
			pref_label:    "Config level"
			definition:    "One of config's precedence levels (`Default`, `File`, `Env`, `Override`, `Scope`)."
			source:        ["tep-3", "model-0004-config-precedence"]
			hidden_labels: ["config layer", "config tier"]
			head:          "domain"
			group:         "Operating environment"
		}
		feature_flag: {
			pref_label: "Feature flag"
			definition: "Strictly boolean hierarchical toggle controlling flat `if/else` routing, optimized for deletion."
			source:     ["model-0001-software-channels"]
			head:       "domain"
			group:      "Operating environment"
		}
		channel: {
			pref_label: "Channel"
			definition: "Named, cascading inheritable map of feature flags (`stable` total base → `beta` → `alpha` → dev/test overrides), supporting live switching. Never a messaging term."
			source:     ["model-0001-software-channels"]
			head:       "domain"
			group:      "Operating environment"
		}
		observer: {
			pref_label: "Observer"
			definition: "An in-process callback registered with `observe(...)` on config or a channel, called when its value changes. Never a bus subscription."
			source:     ["model-0004-config-precedence"]
			head:       "domain"
			group:      "Operating environment"
		}
		identity: {
			pref_label: "Identity"
			definition: "Who an action acts as. Resolved once by the entrypoint's `app/` call and passed explicitly; never read ambiently deep in `app/`."
			source:     ["standard-api-and-entrypoints"]
			head:       "domain"
			group:      "Operating environment"
		}
		control_surface: {
			pref_label: "Control surface"
			definition: "Any explicit interface through which a human or agent invokes or observes a capability (CLI, harness hook, TUI, GUI, HTTP/WebSocket, MCP, Unix socket, `mise` task, or library import)."
			source:     ["adr-0004"]
			head:       "domain"
			group:      "Operating environment"
		}
		control_plane: {
			pref_label: "Control plane"
			definition: "The composed set of control surfaces (plus live full-duplex introspection on `service` apps) that lets humans and agents operate, debug, test, and evolve a system."
			source:     ["adr-0003"]
			head:       "domain"
			group:      "Operating environment"
		}
		control_socket: {
			pref_label: "Control socket"
			definition: "Default local Unix-domain-socket adapter implementing a `service` control plane, exposing the same action names as the CLI."
			source:     ["adr-0003"]
			head:       "domain"
			group:      "Operating environment"
		}
		backing_service: {
			pref_label: "Backing service"
			definition: "External stateful resource (SQLite/Postgres, NATS, object store, NAS, external API) accessed strictly through a Config-addressed adapter in `adapters/`."
			source:     ["The Twelve-Factor App, IV"]
			head:       "domain"
			group:      "Operating environment"
		}
		telemetry: {
			pref_label: "Telemetry"
			definition: "Structured operational and CI signals: OpenTelemetry (OTel) traces/metrics and JSONL event logs."
			source:     ["OpenTelemetry"]
			head:       "domain"
			group:      "Operating environment"
		}
		host: {
			pref_label: "Host"
			definition: "A machine on the tailnet, addressed by its bare hostname. Runs one leaf. Never a terminal or pane."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus participants"
		}
		agent: {
			pref_label: "Agent"
			definition: "An LLM working in a harness session. Addressed by its member or label, never by its LLM's name. Narrowly scoped: `OneJev` is a System One classifier and non-LLM compute uses `compute modality`."
			source:     ["model-0007-bus", "e0da/tau#651"]
			head:       "domain"
			group:      "Bus participants"
		}
		harness: {
			pref_label: "Harness"
			definition: "The agent program a pane runs (Claude Code, Antigravity). Harness hooks connect it to the bus. Never an address."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus participants"
		}
		pane: {
			pref_label: "Pane"
			definition: "One terminal pane that runs one agent session."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus participants"
		}
		terminal: {
			pref_label: "Terminal"
			definition: "Port (`contracts.terminal.Terminal`) for the program that holds panes: gives a pane's identity and shows its label. Rex is one driver."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus participants"
		}
		member: {
			pref_label: "Member"
			definition: "Anything that has joined the bus: a pane, a trigger runner, a script. Identified by a `member` TypeID, unique across hosts and stable for its life. Has one inbox and one address."
			source:     ["model-0007-bus", "TypeID spec v0.3"]
			head:       "domain"
			group:      "Bus participants"
		}
		label: {
			pref_label: "Label"
			definition: "A unique, human-chosen name (`[a-z0-9-]+`, never containing `_`, so a label never looks like an id) a member claims at join, such as `reviewer`. Released at leave. Shown on the pane by its terminal."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus participants"
		}
		topic: {
			pref_label: "Topic"
			definition: "A dot-separated name messages are published on. Patterns use `*` (one token) and a trailing `>` (one or more)."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus messages"
		}
		reserved_topic: {
			pref_label: "Reserved topic"
			definition: "A topic tau owns, derived as `<resource>.<id-or-key>`: `member.<member-id>` and `label.<label>` (addresses), `state.<key>` (changes)."
			source:     ["model-0007-bus", "tep-3"]
			head:       "domain"
			group:      "Bus messages"
		}
		message: {
			pref_label: "Message"
			definition: "One published item, as a CloudEvent (structured JSON mode of the NATS binding): `id` (a `message` TypeID), `type` (derived by C4 as `tau.bus.<resource>.<event word>`), `source` (`/member/<member-id>`), `time`, `data`, and its trace."
			source:     ["CloudEvents v1.0.2", "model-0007-bus"]
			head:       "domain"
			group:      "Bus messages"
		}
		message_log: {
			pref_label: "Message log"
			definition: "Every message the hub holds, in order. `bus.message.export` writes it as JSONL, one CloudEvent per line."
			source:     ["model-0007-bus"]
			head:       "log"
			group:      "Bus messages"
		}
		subscription: {
			pref_label: "Subscription"
			definition: "A topic pattern a member listens to, held by NATS as one durable consumer, so creating or deleting it is atomic and there is no list to race over."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus messages"
		}
		inbox: {
			pref_label: "Inbox"
			definition: "Every message waiting on a member's subscriptions, kept while the member is away. Drained across its consumers in id order; a message two patterns both match is taken once."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus messages"
		}
		address: {
			pref_label: "Address"
			definition: "A member's reserved topics (`member.<member-id>`, `label.<label>`). Not a separate mechanism: just topics every member subscribes to."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus messages"
		}
		at_most_once_processing: {
			pref_label:    "At-most-once processing"
			definition:    "A member takes each message id at most once, even when the transport redelivers after its dedupe window (model-0007 invariant 1)."
			source:        ["tep-3", "model-0007-bus"]
			hidden_labels: ["take once", "take-once"]
			head:          "domain"
			group:         "Bus messages"
		}
		revision: {
			pref_label: "Revision"
			definition: "The number of a key's current value. Every write makes a new one."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus tracked state"
		}
		compare_and_set_cas: {
			pref_label: "Compare-and-set (CAS)"
			definition: "A write that lands only if the key is still at the revision the writer read. A stale writer re-reads, re-applies its partial update, and retries, so no update is lost (model-0007 invariant 2)."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus tracked state"
		}
		change: {
			pref_label: "Change"
			definition: "The message published on `state.<key>` when a write changes the value: the whole new value and its revision, never the patch. A write that changes nothing publishes nothing."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus tracked state"
		}
		snapshot: {
			pref_label:   "Retained value"
			definition:   "The current value, routed to a member's own address when it subscribes to `state.<key>`, with `state.<key>` as its message topic, so a late subscriber starts current and no one else is told."
			source:       ["MQTT v5.0 retained messages", "model-0007-bus", "e0da/tau#651"]
			history_note: ["Renamed from Snapshot to Retained value in v2 (#651) to align with MQTT and distinguish bus state delivery from PR provenance records."]
			head:         "domain"
			group:        "Bus tracked state"
		}
		history: {
			pref_label: "History"
			definition: "The log of a key's last values with their revisions. Exports as JSONL."
			source:     ["model-0007-bus"]
			head:       "log"
			group:      "Bus tracked state"
		}
		trigger: {
			pref_label: "Trigger"
			definition: "A subscription bound to a command: each matching message runs the command with the body on stdin."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus reactions"
		}
		trigger_runner: {
			pref_label: "Trigger runner"
			definition: "The member, one per host, that runs that host's triggers, one trigger run at a time with a timeout. Its UUID is derived from the host name (UUIDv5), so there is nothing to store. Supervised by the OS (`launchd`). Never a CI runner."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus reactions"
		}
		trigger_run: {
			pref_label: "Trigger run"
			definition: "One run of a trigger's command for one message. Identified by a `trigger_run` TypeID."
			source:     ["model-0007-bus", "tep-3"]
			head:       "run"
			group:      "Bus reactions"
		}
		trigger_run_log: {
			pref_label: "Trigger run log"
			definition: "Each trigger run: trigger, message id, trace, start, duration, exit code, output tail. Kept in the host's leaf stream and sourced to the hub, so one export covers every host. `bus.trigger_run.export` writes it as JSONL."
			source:     ["model-0007-bus", "tep-3"]
			head:       "log"
			group:      "Bus reactions"
		}
		hops: {
			pref_label: "Hops"
			definition: "How many trigger runs led to a message. A message a trigger publishes carries its parent's hops plus one."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus reactions"
		}
		hop_limit: {
			pref_label: "Hop limit"
			definition: "The most hops a message may carry (4). A trigger never publishes past it, so trigger loops end."
			source:     ["model-0007-bus"]
			head:       "domain"
			group:      "Bus reactions"
		}
		harness_hook: {
			pref_label:   "Harness hook"
			definition:   "A harness's own lifecycle extension point (such as pre-tool, post-tool, or stop hooks) invoked as an entrypoint to inject context, steer, or gate an agent session. Never a git hook."
			source:       ["model-0006-agent-mail", "e0da/tau#651"]
			history_note: ["Generalized in v2 (#651) to remove hardcoded CLI and storage implementation details."]
			head:         "domain"
			group:        "Agent attention"
		}
		hook_decision: {
			pref_label: "Hook decision"
			definition: "One harness hook's outcome (`inject`, `block` or `allow`), identified by a `hook_decision` TypeID."
			source:     ["model-0006-agent-mail", "tep-3"]
			head:       "verdict"
			group:      "Agent attention"
		}
		wake: {
			pref_label: "Wake"
			definition: "A hint that an inbox may have changed. May be lost; correctness never depends on it."
			source:     ["model-0006-agent-mail"]
			head:       "domain"
			group:      "Agent attention"
		}
		steering: {
			pref_label: "Steering"
			definition: "Delivering messages into a running turn (between tool calls) rather than queuing them for the next one."
			source:     ["model-0006-agent-mail"]
			head:       "domain"
			group:      "Agent attention"
		}
		idle_gate: {
			pref_label: "Idle gate"
			definition: "A harness hook that blocks an agent going idle while its inbox has messages."
			source:     ["model-0006-agent-mail"]
			head:       "gate"
			group:      "Agent attention"
		}
		lost_wakeup: {
			pref_label:    "Lost wakeup"
			definition:    "Every agent idle while messages wait. The bus must make it unreachable (model-0006)."
			source:        ["model-0006-agent-mail"]
			hidden_labels: ["silent stop"]
			head:          "domain"
			group:         "Agent attention"
		}
		hub: {
			pref_label: "Hub"
			definition: "The always-on NATS server every leaf links to. Holds the hub stream and the key-value buckets."
			source:     ["NATS leaf nodes", "model-0007-bus"]
			head:       "domain"
			group:      "Bus transport (NATS, adapter-only)"
		}
		leaf: {
			pref_label: "Leaf"
			definition: "The NATS server on each host. Local clients connect to it. Keeps accepting publishes while the hub is away."
			source:     ["NATS leaf nodes"]
			head:       "domain"
			group:      "Bus transport (NATS, adapter-only)"
		}
		jetstream_domain: {
			pref_label: "JetStream domain"
			definition: "The name that keeps a leaf's streams apart from the hub's (`hub`, or the host name). Unrelated to `domain/`."
			source:     ["NATS JetStream"]
			head:       "domain"
			group:      "Bus transport (NATS, adapter-only)"
		}
		leaf_stream_hub_stream: {
			pref_label: "Leaf stream / Hub stream"
			definition: "`BUS_<jetstream-domain>` takes this host's publishes; `BUS` on the hub sources every leaf stream into one. The hub stream is the message log."
			source:     ["NATS JetStream"]
			head:       "domain"
			group:      "Bus transport (NATS, adapter-only)"
		}
		durable_consumer: {
			pref_label: "Durable consumer"
			definition: "NATS's queue for one subscription: named `<member-id>_<pattern-hash>`, filtered to its one topic pattern."
			source:     ["NATS JetStream"]
			head:       "domain"
			group:      "Bus transport (NATS, adapter-only)"
		}
		kv_bucket: {
			pref_label: "KV bucket"
			definition: "A hub key-value store: `bus_labels` (create claims), `bus_seen` (taken ids, 30-day TTL), `bus_state` (tracked state, history 16)."
			source:     ["NATS JetStream key-value"]
			head:       "store"
			group:      "Bus transport (NATS, adapter-only)"
		}
		dedupe_window: {
			pref_label: "Dedupe window"
			definition: "How long NATS drops a repeated `Nats-Msg-Id`. Too short to rely on alone, which is why at-most-once processing keeps its own record."
			source:     ["NATS JetStream"]
			head:       "domain"
			group:      "Bus transport (NATS, adapter-only)"
		}
		nats_cli: {
			pref_label: "nats CLI"
			definition: "The tool for anything below tau's vocabulary: streams, consumers, buckets, servers. `tau bus status` shows only members, labels, inboxes, state and triggers, and never rebuilds a NATS admin view."
			source:     ["NATS"]
			head:       "domain"
			group:      "Bus transport (NATS, adapter-only)"
		}
		mailbox: {
			pref_label: "Mailbox"
			definition: "Agent mail's store of every agent's inbox."
			source:     ["model-0006-agent-mail"]
			never:      [{pattern: "\\b(bus|member'?s?) mailbox(es)?\\b", use: "address (a member's reserved topics)"}]
			head:       "store"
			group:      "Agent mail"
		}
		workspace: {
			pref_label:    "Workspace"
			definition:    "Top-level language directory (`py/`, `ex/`, `rs/`, `js/`) owning shared lint, typecheck, and boundary rules for that language and toolchain."
			source:        ["adr-0001", "adr-0002", "e0da/tau#651"]
			hidden_labels: ["substrate"]
			history_note:  ["Absorbed the language-directory sense of Runtime in v2 (#651)."]
			head:          "domain"
			group:         "Repository and delivery"
		}
		package: {
			pref_label:   "Package"
			definition:   "Single flat language-native package per workspace (`py/`, `ex/`, `rs/`, `js/`), declared by its workspace manifest (`pyproject.toml`, `mix.exs`, `Cargo.toml`, `package.json`). Programs are thin files under `entrypoints/` exposed through the manifest; never a loose executable."
			source:       ["adr-0001", "e0da/tau#651"]
			history_note: ["Generalized across polyglot workspaces in v2 (#651)."]
			head:         "domain"
			group:        "Repository and delivery"
		}
		ring: {
			pref_label:   "Ring"
			definition:   "An overlay tier in the `tau + overlays` chain, distinct from a hexagonal code `Layer`."
			source:       ["tep-2", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) to distinguish overlay tiers from hexagonal code layers."]
			head:         "domain"
			group:        "Repository and delivery"
		}
		module: {
			pref_label: "Module"
			definition: "Cohesive unit inside a package following the deep-module principle: a narrow public interface hiding substantial internal complexity."
			source:     ["Ousterhout, A Philosophy of Software Design"]
			head:       "domain"
			group:      "Repository and delivery"
		}
		artifact: {
			pref_label: "Artifact"
			definition: "Built distributable output from a package (binary, wheel, release tarball, Homebrew formula)."
			source:     ["adr-0001"]
			head:       "domain"
			group:      "Repository and delivery"
		}
		metapackage: {
			pref_label:    "Metapackage"
			definition:    "A Homebrew formula that installs a curated set of artifacts for a seat or role."
			source:        ["tep-3", "Debian", "Homebrew"]
			hidden_labels: ["formula bundle"]
			head:          "domain"
			group:         "Repository and delivery"
		}
		overlay: {
			pref_label:    "Overlay"
			definition:    "A repo layered on tau that extends it only through tau's extension points and consumes tag-pinned tau without duplicating its guidance or config."
			source:        ["tep-2"]
			hidden_labels: ["private overlay"]
			head:          "domain"
			group:         "Repository and delivery"
		}
		tau_overlays: {
			pref_label:    "tau + overlays"
			definition:    "tau as resolved from where you stand, walking up overlays bottom-up (in tau itself, it is just tau). Use `repo` to name a single repository without overlay resolution."
			source:        ["tep-0", "tep-2"]
			hidden_labels: ["effective tau"]
			never:         [{pattern: "\beffective tau\b", use: "tau + overlays (rejected alternative)"}]
			head:          "domain"
			group:         "Repository and delivery"
		}
		principal: {
			pref_label:   "Principal"
			definition:   "An authenticated actor (human sovereign, integrator app, reviewer app, or release app) holding explicit scoped capabilities inside a trust boundary, distinct from `identity`."
			source:       ["e0da/tau#665"]
			history_note: ["Added in v2.1 (#665) for three-principal GitHub authority."]
			head:         "owner"
			group:        "Repository and delivery"
		}
		capability: {
			pref_label:   "Capability"
			definition:   "A Miller OCAP authority grant binding a principal to specific permitted actions on a target resource."
			source:       ["Miller OCAP", "e0da/tau#665"]
			history_note: ["Added in v2.1 (#665) to distinguish OCAP authority grants from async capability requests."]
			head:         "gate"
			group:        "Repository and delivery"
		}
		auto_merge_pointer: {
			pref_label:   "Auto-merge pointer"
			definition:   "The unique open PR in a repo stack whose `base == main` and that may have GitHub `auto-merge` armed."
			source:       ["e0da/tau#665"]
			history_note: ["Added in v2.1 (#665) for single-pointer auto-merge safety."]
			head:         "pin"
			group:        "Repository and delivery"
		}
		schema: {
			pref_label:    "Schema"
			definition:    "Canonical versioned schema authored in CUE (`schemas/*.cue`) and exported deterministically to JSON Schema 2020-12 for cross-runtime validation and code generation."
			source:        ["tep-3", "JSON Schema 2020-12"]
			hidden_labels: ["interchange IR"]
			head:          "domain"
			group:         "Repository and delivery"
		}
		provenance_attestation: {
			pref_label: "Provenance / Attestation"
			definition: "Cryptographic binding (`git tag -s`, GitHub Artifact Attestations, Homebrew SHA-256) linking release tag, commit SHA, workflow run, and built artifact."
			source:     ["GitHub Artifact Attestations", "SLSA"]
			head:       "domain"
			group:      "Repository and delivery"
		}
		deprecation: {
			pref_label: "Deprecation"
			definition: "Staged sunset of a public or multi-PR internal API using native markers, an AI-consumable migration note, and `ast-grep` caller auditing until callers hit zero."
			source:     ["guide-releases-and-deprecation"]
			head:       "domain"
			group:      "Repository and delivery"
		}
		verification_tiers: {
			pref_label: "Verification tiers"
			definition: "Property classes that determine which evidence kinds apply: structural and policy contracts, behavioral state machines, unbounded proofs, acceptance, and code-level falsification."
			source:     ["guide-model-to-ship", "e0da/tau#673"]
			head:       "tier"
			group:      "Process, modeling and verification"
		}
		evidence_kinds: {
			pref_label: "Evidence kinds"
			definition: "Forms of verification recorded for an obligation, such as an ITF replay, a Lean 4 proof, a characterization test, or a drift check."
			source:     ["guide-model-to-ship", "e0da/tau#673"]
			head:       "model"
			group:      "Process, modeling and verification"
		}
		behavioral_model: {
			pref_label:   "Behavioral model"
			definition:   "Executable state-machine or temporal model verified before freezing a spec (Quint with the Rust evaluator or Apalache)."
			source:       ["guide-model-to-ship", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) as a qualified kind of the `model` primitive."]
			head:         "model"
			group:        "Process, modeling and verification"
		}
		structural_model: {
			pref_label:   "Structural model"
			definition:   "Checked representation of layers, ports, drivers, boundaries, and programs (such as `schemas/architecture.cue`)."
			source:       ["tep-4", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) as a qualified kind of the `model` primitive."]
			head:         "model"
			group:        "Process, modeling and verification"
		}
		data_model: {
			pref_label:   "Data model"
			definition:   "Checked representation of domain types, records, schemas, and invariants (such as `schemas/*.cue`)."
			source:       ["tep-3", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) as a qualified kind of the `model` primitive."]
			head:         "model"
			group:        "Process, modeling and verification"
		}
		ui_model: {
			pref_label:   "UI model"
			definition:   "Checked representation of UI objects, concepts, design tokens, and layout primitives (such as `schemas/ui.cue` and `schemas/design_tokens.cue`)."
			source:       ["schemas/ui.cue", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) as a qualified kind of the `model` primitive."]
			head:         "model"
			group:        "Process, modeling and verification"
		}
		assurance_model: {
			pref_label:   "Assurance model"
			definition:   "Checked representation of verification gates, truth labels, calibration rules, and graduation criteria (such as `schemas/assurance.cue`)."
			source:       ["schemas/assurance.cue", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) as a qualified kind of the `model` primitive."]
			head:         "model"
			group:        "Process, modeling and verification"
		}
		system_model: {
			pref_label:   "System model"
			definition:   "The composed set of behavioral, structural, data, UI, and assurance models describing a system across its levels of detail."
			source:       ["e0da/tau#651"]
			history_note: ["Added in v2 (#651) as the composition of qualified `model` kinds."]
			head:         "model"
			group:        "Process, modeling and verification"
		}
		level_of_detail: {
			pref_label:   "Level of detail"
			definition:   "Zoom level in a system model (for example, C4 system context view, container, component, or code view), distinct from a hexagonal code `Layer`."
			source:       ["C4 model", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) to distinguish model zoom levels from hexagonal code layers."]
			head:         "domain"
			group:        "Process, modeling and verification"
		}
		pr_record: {
			pref_label:   "PR record"
			definition:   "Durable point-in-time provenance record of a pull request's reviewed heads, check outcomes, and review verdicts."
			source:       ["model-0020-pr-provenance", "e0da/tau#651"]
			history_note: ["Added in v2 (#651) to replace the PR provenance sense of Snapshot."]
			head:         "record"
			group:        "Process, modeling and verification"
		}
		adr: {
			pref_label: "ADR"
			definition: "Architecture Decision Record linking a consequential decision, alternatives considered, and rationale to code and specs."
			source:     ["Nygard, Documenting Architecture Decisions (2011)", "adr-0000"]
			head:       "record"
			group:      "Process, modeling and verification"
		}
		tep: {
			pref_label: "TEP"
			definition: "Tau Enhancement Proposal: a governed design doc for a change that spans the repo."
			source:     ["tep-11"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		spec: {
			pref_label: "Spec"
			definition: "Behavioral specification (`docs/specs/<slug>.md`) linked to an upstream model doc and backed by an executable Gherkin `.feature` file run in `mise run test`."
			source:     ["guide-model-to-ship"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		governed_doc: {
			pref_label: "Governed doc"
			definition: "Markdown file under `docs/` with CUE-validated YAML front matter, indexed in `docs/INDEX.md`."
			source:     ["standard-formats"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		guide: {
			pref_label:    "Guide"
			definition:    "Governed doc (`docs/guides/<slug>.md`, kind `guide`) that says how to do a recurring piece of work, step by step. \"Workflow\" keeps its GitHub Actions sense."
			source:        ["standard-formats"]
			hidden_labels: ["workflow doc"]
			head:          "domain"
			group:         "Process, modeling and verification"
		}
		standard: {
			pref_label: "Standard"
			definition: "Governed doc (`docs/standards/<slug>.md`, kind `standard`) that sets a rule code or docs must meet, and how it is checked."
			source:     ["standard-formats"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		principle: {
			pref_label: "Principle"
			definition: "Governed doc (`docs/principles/<slug>.md`, kind `principle`) that names a reason to prefer one choice over another. Cited by name where it changed a decision."
			source:     ["principle-engineering"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		github_issue: {
			pref_label: "GitHub issue"
			definition: "A record filed in the owning repository. Its GitHub labels record its classification."
			source:     ["tau#375", "tau#417"]
			head:       "record"
			group:      "Process, modeling and verification"
		}
		github_issue_label: {
			pref_label: "GitHub issue label"
			definition: "Repository metadata with a name, RGB color, and description that GitHub can attach to issues for filtering."
			source:     ["GitHub Labels API", "tau#417"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		git_hook: {
			pref_label: "Git hook"
			definition: "A gate run by git through lefthook (`pre-commit`, `commit-msg`, `pre-push`). Each command runs through `tau repo git-hook run`. Never a harness hook."
			source:     ["git hooks", "lefthook"]
			head:       "gate"
			group:      "Process, modeling and verification"
		}
		review: {
			pref_label:    "Review"
			definition:    "A GitHub pull request review: an author, a `commit_id` and a review verdict. GitHub is the authority; tau may maintain a mirror of `PR record`s with an explicit freshness rule."
			source:        ["tep-3", "GitHub pull request reviews", "e0da/tau#651"]
			hidden_labels: ["review receipt"]
			history_note:  ["Updated in v2 (#651) from 'tau keeps no copy' to authority-vs-mirror with explicit freshness rules."]
			head:          "record"
			group:         "Process, modeling and verification"
		}
		review_verdict: {
			pref_label: "Review verdict"
			definition: "A review's outcome, one of GitHub's review states: `APPROVED`, `CHANGES_REQUESTED`, `COMMENTED` or `DISMISSED`. GitHub's field name, `state`, stays inside the forge adapter (C9)."
			source:     ["tep-3", "GitHub review states"]
			head:       "verdict"
			group:      "Process, modeling and verification"
		}
		onejev: {
			pref_label: "OneJev"
			definition: "Local single-pass calibrated System One classifier invoked via `qev`."
			source:     ["OmniJev/OneJev", "e0da/tau#633"]
			never:      [{pattern: "(?i)\\bOneJev\\b[^.\\n]{0,40}\\b(LLM|chatbot)\\b|\\b(LLM|chatbot)\\b[^.\\n]{0,40}\\bOneJev\\b", use: "OneJev (a local System One classifier)"}]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		noul: {
			pref_label: "Noul"
			definition: "TypeSafe System One binary question primitive (`noul`) returning `p_yes` in `[0, 1]` and confidence `max(p_yes, 1 - p_yes)`."
			source:     ["OmniJev/OneJev", "OmniJev/Flide", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		choice: {
			pref_label: "Choice"
			definition: "TypeSafe System One categorical question primitive (`choice`) over disjoint class labels returning per-label probabilities and uniform-rescaled confidence `(max(p) - 1/k) / (1 - 1/k)`."
			source:     ["OmniJev/OneJev", "OmniJev/Flide", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		score: {
			pref_label: "Score"
			definition: "TypeSafe System One ordinal question primitive (`score`) over ordered levels `0..k-1` returning `expected_score` and center-MAD confidence normalized against `center = (k - 1) / 2`."
			source:     ["OmniJev/OneJev", "OmniJev/Flide", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		abstain: {
			pref_label: "Abstain"
			definition: "Closed-set classification outcome emitted when confidence is strictly below `min_confidence`, routing the subject to human review or fallback."
			source:     ["model-0014-classifier-ladder", "e0da/tau#596"]
			head:       "verdict"
			group:      "Classification and telemetry"
		}
		calibration: {
			pref_label: "Calibration"
			definition: "Measured alignment between predicted probabilities and observed outcomes (precision, recall, ECE, and Brier score) over labelled evaluation cases."
			source:     ["model-0014-classifier-ladder", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		classification_verdict: {
			pref_label: "Classification verdict"
			definition: "The judged output of a classification question: predicted class label or `abstain`, confidence in `[0, 1]`, and raw probability distribution."
			source:     ["tep-3", "e0da/tau#596"]
			head:       "verdict"
			group:      "Classification and telemetry"
		}
		outcome: {
			pref_label: "Outcome"
			definition: "Observed ground-truth result (GitHub review verdict, merged test presence, or manual correction) joined to a classification telemetry record within the same `cache_scope`."
			source:     ["e0da/tau#596"]
			head:       "record"
			group:      "Classification and telemetry"
		}
		question_bundle: {
			pref_label: "Question bundle"
			definition: "A multi-question `/v1/systemone` request evaluated over one shared classification input in exact declared question order."
			source:     ["OmniJev/OneJev", "e0da/tau#583", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		classification_input: {
			pref_label: "Classification input"
			definition: "The structured payload evaluated by a classifier (named `state` on the `/v1/systemone` wire; qualified in prose so `state` remains reserved for bus tracked state)."
			source:     ["tep-3", "OmniJev/Flide", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		class_label: {
			pref_label: "Class label"
			definition: "One named option in a `choice` or `score` classification task (qualified in prose so `label` remains distinct from bus labels and GitHub issue labels)."
			source:     ["tep-3", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		decision_graph: {
			pref_label: "Decision graph"
			definition: "A directed graph of small reliable decision nodes connected by decision edges to terminal decisions or human review; today's ladder (a line) and per-file question bundle (one call) are its two simplest cases (distinct from a ladder `rung` and terminal `route`)."
			source:     ["tep-3", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		decision_node: {
			pref_label: "Decision node"
			definition: "One unit of work in a decision graph: a single System One question (`question_id`), deterministic check, or heuristic, scored and calibrated on its own (distinct from a ladder `rung`)."
			source:     ["tep-3", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		decision_edge: {
			pref_label: "Decision edge"
			definition: "A directed transition out of a decision node, chosen by answer and confidence, leading to another decision node, a terminal decision, or human review (distinct from a terminal `route`)."
			source:     ["tep-3", "e0da/tau#596"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		decision_leaf: {
			pref_label: "Decision leaf"
			definition: "An atomic node in a decision graph (a System One question, deterministic check, heuristic, or human reviewer) returning a 3-valued verdict (`pass`, `fail`, or `abstain`) with `#598`-grounded confidence/probability metadata and evidence (distinct from a ladder `rung` and terminal `route`)."
			source:     ["tep-3", "e0da/tau#601"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		decision_combinator: {
			pref_label: "Decision combinator"
			definition: "A pure composition operator (`all`, `any`, `k-of-n`, `sequence`, `branch`, `map`, `fallback`) combining 3-valued verdicts from decision leaves or subgraphs under Strong Kleene (`K_3`) and selective-functor laws (distinct from a ladder `rung` and terminal `route`)."
			source:     ["tep-3", "e0da/tau#601"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		truth_label: {
			pref_label: "Truth label"
			definition: "Outcome-grounded defect signal from production bugs, reverts, fix PRs, miss issues, review defects found, or human UAT (`#TruthLabelKind`) used to evaluate assurance gates; distinct from advisory diagnostic labels."
			source:     ["e0da/tau#633", "schemas/assurance.cue"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		diagnostic_label: {
			pref_label: "Diagnostic label"
			definition: "Diagnostic outcome or agreement signal (`#DiagnosticLabelKind`: `agreement_l3_l4`, `review_clean`, `randomized_audit`) tracked for monitoring; cannot satisfy `enforcing` graduation or substitute for FNR truth labels (distinct from `evidence_producers` such as CI checks or classifiers)."
			source:     ["e0da/tau#633", "schemas/assurance.cue"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		assurance_control_loop: {
			pref_label: "Assurance control loop"
			definition: "TEP-12 advisory-first verification loop combining `schemas/assurance.cue`, mandatory cheap baselines, PR-cluster bootstrap evaluation, and explicit graduation gates."
			source:     ["e0da/tau#633", "schemas/assurance.cue"]
			head:       "domain"
			group:      "Classification and telemetry"
		}
		itf: {
			pref_label: "ITF"
			definition: "Informal Trace Format: JSON trace interchange format emitted by Quint (`--out-itf`) and Apalache encoding state-machine executions (`#meta`, `vars`, `states`) for deterministic replay against implementations."
			source:     ["Informal Trace Format (Quint/Apalache)", "e0da/tau#622"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		itf_replay_driver: {
			pref_label: "ITF replay driver"
			definition: "Executable test registered in `schemas/models.cue` `itf_drivers` that runs a Quint model to produce live ITF traces and replays every step against the pure-domain implementation to verify conformance."
			source:     ["e0da/tau#622", "schemas/models.cue"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		quint: {
			pref_label: "Quint"
			definition: "Executable specification language with Rust and TypeScript simulators plus Apalache symbolic backend used to model state machines, test invariants, and emit ITF traces."
			source:     ["Informal Systems Quint", "e0da/tau#617"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		apalache: {
			pref_label: "Apalache"
			definition: "SMT-backed bounded symbolic model checker for TLA+ and Quint specifications; only Apalache-checked models earn `verified` status, whereas `quint run` random simulation is `simulated`."
			source:     ["Apalache Model Checker", "e0da/tau#545", "schemas/models.cue", "e0da/tau#617"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		seeded_defect: {
			pref_label: "Seeded defect"
			definition: "Deliberately broken model action in `*_defects.qnt` paired with one or more invariants to prove each invariant is non-vacuous and catches that failure mode."
			source:     ["schemas/models.cue", "e0da/tau#617"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		progress_witness: {
			pref_label: "Progress witness"
			definition: "Negated-goal invariant in a Quint model whose violation proves a guarded or mitigated system still reaches useful completed states rather than satisfying safety by deadlocking."
			source:     ["schemas/models.cue", "e0da/tau#645"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		fault_containment_proof: {
			pref_label: "Fault-containment proof"
			definition: "Three-part Quint verification proving an anticipated fault breaks an invariant unguarded, the same fault with a routing guard preserves the invariant, and a progress witness remains reachable."
			source:     ["schemas/models.cue"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		compute_modality: {
			pref_label: "Compute modality"
			definition: "Execution mechanism assigned to a step or port (`deterministic`, `formal`, `stochastic`, `perceptual_s1`, `generative_s2`, `specialized_api`, `human`), tracked on `miss` issues when routing to the wrong modality creates a bottleneck."
			source:     ["e0da/tau#637"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		capability_request: {
			pref_label:   "Capability request"
			definition:   "Async, low-friction request filed by a session for a missing workspace affordance, triaged and clustered before entering the full-fidelity build, review, and release pipeline with milestone notifications on `tau bus`. Distinct from an OCAP `Capability` grant."
			source:       ["docs/models/0021-capability-lifecycle.md", "e0da/tau#645", "e0da/tau#665"]
			history_note: ["Disambiguated in v2.1 (#665) from Miller OCAP `Capability` grants."]
			head:         "domain"
			group:        "Process, modeling and verification"
		}
		overlay_pin: {
			pref_label: "Overlay pin"
			definition: "Exact lockfile commit of the repository beneath an overlay in the overlay chain (optionally named by a release tag), governing which capabilities and CI workflows that overlay has adopted."
			source:     ["tep-0", "tep-2"]
			head:       "pin"
			group:      "Process, modeling and verification"
		}
		design_token: {
			pref_label: "Design token"
			definition: "Semantic UI visual value — color, spacing, radius, or typography — defined in `schemas/design_tokens.cue` and compiled deterministically into `tokens.css`."
			source:     ["schemas/design_tokens.cue", "e0da/tau#638"]
			head:       "domain"
			group:      "UI and design system"
		}
		layout_primitive: {
			pref_label: "Layout primitive"
			definition: "Closed structural composition component — `stack`, `cluster`, `sidebar`, `split`, `grid`, `panel`, or `inset` — declared in `schemas/design_tokens.cue` and enforced for bounded nesting depth."
			source:     ["schemas/design_tokens.cue", "e0da/tau#638"]
			head:       "domain"
			group:      "UI and design system"
		}
		ooux: {
			pref_label: "OOUX"
			definition: "Object-Oriented UX: modeling shared domain objects, attributes, relations, and affordances in `schemas/ui.cue` before building views."
			source:     ["Sophia Prater, OOUX", "schemas/ui.cue", "e0da/tau#638"]
			head:       "domain"
			group:      "UI and design system"
		}
		ui_concept: {
			pref_label: "UI concept"
			definition: "Independent reusable behavioral unit, following Daniel Jackson's Concept Design, bound in `schemas/ui.cue` to a formal model in `schemas/models.cue`."
			source:     ["Daniel Jackson, The Essence of Software (2021)", "schemas/ui.cue", "e0da/tau#638"]
			head:       "domain"
			group:      "UI and design system"
		}
		design_gap: {
			pref_label: "Design gap"
			definition: "Sanctioned gap record (planned `design-gap` issue kind under #638) filed when the closed UI boundary lacks a needed affordance or primitive, instead of bypassing policy with raw styles."
			source:     ["e0da/tau#638"]
			head:       "record"
			group:      "UI and design system"
		}
		approval: {
			pref_label: "Approval"
			definition: "A review whose verdict is `APPROVED`, by someone other than the pull request's author, kept current while its change kind to the head is not `REWORK`."
			source:     ["tep-3"]
			head:       "verdict"
			group:      "Process, modeling and verification"
		}
		change_kind: {
			pref_label: "Change kind"
			definition: "Gerrit's classification of how a commit differs from a reviewed one: `NO_CHANGE`, `NO_CODE_CHANGE`, `TRIVIAL_REBASE` or `REWORK`. On a stacked pull request, tau's gate tells `REWORK` from the rest by comparing `git patch-id --verbatim`."
			source:     ["tep-3", "Gerrit"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		nit: {
			pref_label: "Nit"
			definition: "A non-blocking review finding, filed as a `nit` issue. A review ranks each finding Blocker or Nit."
			source:     ["tep-3", "tep-11"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		gate_run: {
			pref_label: "Gate run"
			definition: "One run of a gate at a tier. Its record is a gate run record."
			source:     ["tep-3", "tep-1"]
			head:       "run"
			group:      "Process, modeling and verification"
		}
		operator: {
			pref_label: "Operator"
			definition: "The person who runs tau and controls its stores and config."
			source:     ["tep-3"]
			head:       "owner"
			group:      "Process, modeling and verification"
		}
		maintainer: {
			pref_label: "Maintainer"
			definition: "The person who approves and merges a change (GitHub's word)."
			source:     ["tep-3", "GitHub"]
			head:       "owner"
			group:      "Process, modeling and verification"
		}
		corrective_action: {
			pref_label:    "Corrective action"
			definition:    "Converting a bug or miss into a durable regression test, lint rule, gate, or doc fix."
			source:        ["ISO 9001 §10.2", "workflow-miss"]
			hidden_labels: ["hill-climb"]
			head:          "domain"
			group:         "Process, modeling and verification"
		}
		red_green_green_red_green: {
			pref_label: "Red-green / Green-red-green"
			definition: "Causal test discipline: observe a failing test before fixing (`red-green`), or pin legacy behavior then verify breakage (`green-red-green`)."
			source:     ["guide-model-to-ship"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		trunk: {
			pref_label: "Trunk"
			definition: "The branch everything merges into."
			source:     ["Graphite", "gh stack", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		stack: {
			pref_label: "Stack"
			definition: "An ordered linear chain of dependent stacked PRs, each based on the one below; foundations at the bottom."
			source:     ["e0da/tau#494", "gh stack", "Graphite"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		stacked_pr: {
			pref_label: "Stacked PR"
			definition: "One pull request in a stack, called a branch (the gh stack and Graphite term). Never called a layer: a layer is an architecture layer (TEP-4)."
			source:     ["e0da/tau#494", "gh stack", "Graphite"]
			never:      [{pattern: "\\b(stack|downstack|upstack) layers?\\b", use: "branch"}]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		downstack_upstack: {
			pref_label: "Downstack / upstack"
			definition: "The stacked PRs below (downstack) or above (upstack) a given stacked PR."
			source:     ["Graphite", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		restack: {
			pref_label: "Restack"
			definition: "Rebase the stacked PRs above onto their new parent; done by the tool or the stack service, never by hand after a merge below."
			source:     ["Graphite", "gh stack", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		shippable: {
			pref_label: "Shippable"
			definition: "Merging it leaves trunk working and it stands alone for users and reviewers."
			source:     ["Scrum potentially shippable increment", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		merge_point: {
			pref_label: "Merge point"
			definition: "The stacked PR on which the maintainer sets auto-merge; everything at and below it merges together. It is the highest stacked PR whose downstack is reviewed, green, QA'd and shippable."
			source:     ["e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		auto_merge: {
			pref_label: "Auto-merge"
			definition: "GitHub's setting that merges a pull request automatically once its requirements pass; set only by the maintainer."
			source:     ["GitHub", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		spike: {
			pref_label: "Spike"
			definition: "A branch off trunk holding the whole feature end to end, rough; kept and stabilized rather than thrown away. Starts as a walking skeleton."
			source:     ["Dan North, Spike and Stabilize", "Alistair Cockburn, Walking Skeleton", "e0da/tau#411", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		peel: {
			pref_label: "Peel"
			definition: "Lift a piece of a spike that has reached quality into a stacked PR off trunk. Delivery sense only; moving a responsibility to a fresh agent is hand off."
			source:     ["e0da/tau#411", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		rebase_the_spike_drop_out: {
			pref_label: "Rebase the spike / drop out"
			definition: "After a peel merges (or onto the peeled stack's tip), rebase the spike so merged pieces drop out."
			source:     ["Linux distro carried-patch practice", "e0da/tau#494"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		two_axis_review: {
			pref_label: "Two-axis review"
			definition: "Independent PR review evaluating (1) spec/intent alignment and (2) repo standards, boundaries, and deep correctness."
			source:     ["guide-pr-review"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		conformance_fixture: {
			pref_label: "Conformance fixture"
			definition: "Language-agnostic golden input/output fixture in `schemas/conformance/`, shared across runtimes to verify behavioral parity, or a valid or refused document for a schema."
			source:     ["tep-1"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		support_matrix: {
			pref_label:    "Support matrix"
			definition:    "Living table tracking which repo-wide invariants are enforced, deferred, or n/a across each runtime."
			source:        ["tep-3"]
			hidden_labels: ["capability matrix"]
			head:          "domain"
			group:         "Process, modeling and verification"
		}
		ci_runner: {
			pref_label: "CI runner"
			definition: "The GitHub Actions machine a workflow job runs on. Never a trigger runner."
			source:     ["GitHub Actions"]
			head:       "domain"
			group:      "Process, modeling and verification"
		}
		risk_proportionate_effort: {
			pref_label:    "Risk-proportionate effort"
			definition:    "Spending reasoning effort, execution scope and verification depth in proportion to risk: high at consequential boundaries, and fast external evidence over speculation."
			source:        ["tep-3", "ISTQB risk-based testing"]
			hidden_labels: ["computational impedance matching"]
			head:          "domain"
			group:         "Process, modeling and verification"
		}
		review_group: {
			pref_label:   "Review group"
			definition:   "Typed named set of principals sharing a review role (`member_kind`, `trust_boundary`), declared independently of transition rules."
			source:       ["e0da/tau#772"]
			history_note: ["Added in v2.2 (#772) for declarative role-and-group PR review quorum policy."]
			head:         "registry"
			group:        "Process, modeling and verification"
		}
		review_quorum: {
			pref_label:   "Review quorum"
			definition:   "Minimum count of distinct, non-author current-head approvals required from a review group to satisfy a policy slot."
			source:       ["e0da/tau#772"]
			history_note: ["Added in v2.2 (#772) for declarative PR review quorum slots."]
			head:         "gate"
			group:        "Process, modeling and verification"
		}
		transition_policy: {
			pref_label:   "Transition policy"
			definition:   "Declarative rule set specifying the review quorums and gates required to advance a pull request (`draft_to_ready` or `ready_to_merge`)."
			source:       ["e0da/tau#772"]
			history_note: ["Added in v2.2 (#772) for Draft-to-Ready and Ready-to-Merge transition policies."]
			head:         "gate"
			group:        "Process, modeling and verification"
		}
		fixup_commit: {
			pref_label:   "Fixup commit"
			definition:   "Additive commit pushed onto a Draft pull request branch to address review findings without amending away reviewed heads (#637, #772)."
			source:       ["e0da/tau#637", "e0da/tau#772"]
			history_note: ["Added in v2.2 (#772) for additive Draft-PR fixup commits."]
			head:         "record"
			group:        "Process, modeling and verification"
		}
		open_feedback: {
			pref_label:   "Open feedback"
			definition:   "Any unresolved review thread, active `CHANGES_REQUESTED` review, untracked finding, or unresolved decision-scorecard blocker that prevents a Draft pull request from advancing to Ready."
			source:       ["e0da/tau#730", "e0da/tau#772"]
			history_note: ["Added in v2.2 (#772) for Draft-to-Ready open-feedback gating."]
			head:         "check"
			group:        "Process, modeling and verification"
		}
		rollout_stage: {
			pref_label:   "Rollout stage"
			definition:   "Ordered deployment wave (such as stage 1 control plane, stage 2 fleet hosts, or stage 3 downstream overlay pins) whose targets may advance only after every prior stage is healthy on the same release (#780)."
			source:       ["e0da/tau#780"]
			history_note: ["Added in v2.3 (#780) for staged push-release to pull-reconciled fleet rollouts."]
			head:         "gate"
			group:        "Process, modeling and verification"
		}
		last_known_good: {
			pref_label:   "Last known good"
			definition:   "The highest-versioned attested release that passed a target health probe and was committed as the safe rollback anchor (#780)."
			source:       ["e0da/tau#780"]
			history_note: ["Added in v2.3 (#780) for monotonic health-gated rollout anchors."]
			head:         "record"
			group:        "Process, modeling and verification"
		}
		release_quarantine: {
			pref_label:   "Release quarantine"
			definition:   "Durable blocklist entry recorded for a release version after a failed health probe so pull reconcilers refuse to retry that version until a newer release is published (#780)."
			source:       ["e0da/tau#780"]
			history_note: ["Added in v2.3 (#780) to prevent failed-release retry thrash."]
			head:         "record"
			group:        "Process, modeling and verification"
		}
		health_gated_rollback: {
			pref_label:   "Health-gated rollback"
			definition:   "Automatic restoration of a rollout target to its last known good version whenever the post-switch health probe fails for a candidate release (#780)."
			source:       ["e0da/tau#780"]
			history_note: ["Added in v2.3 (#780) for automatic post-probe recovery."]
			head:         "gate"
			group:        "Process, modeling and verification"
		}
		rollout_target: {
			pref_label:   "Rollout target"
			definition:   "Declared fleet component (control plane, fleet host, or downstream overlay pin) assigned to a rollout stage, channel, artifact kind, trust boundary, and health probe (#780)."
			source:       ["e0da/tau#780"]
			history_note: ["Added in v2.3 (#780) for declarative fleet rollout targets."]
			head:         "subject"
			group:        "Process, modeling and verification"
		}
		ci_worker_pool: {
			pref_label:   "CI worker pool"
			definition:   "Trust-boundary-scoped fleet of priority-tiered CI workers executing private-repository checks under a dedicated CI GitHub App principal (#788)."
			source:       ["e0da/tau#788"]
			history_note: ["Added in v2.4 (#788) for event-driven private-repository fleet CI."]
			head:         "subject"
			group:        "Process, modeling and verification"
		}
		lease_epoch: {
			pref_label:   "Lease epoch"
			definition:   "Monotonically increasing fencing token issued on each CI job lease grant, distinct from rerun generation, so expired or reclaimed lease holders cannot commit stale verdicts (#788)."
			source:       ["e0da/tau#788"]
			history_note: ["Added in v2.4 (#788) for stale-worker fencing in the fleet CI reactor."]
			head:         "record"
			group:        "Process, modeling and verification"
		}
		rerun_generation: {
			pref_label:   "Rerun generation"
			definition:   "Sequential attempt generation for a CI job key, where duplicate push and pull request deliveries upsert generation 1 and each authenticated same-SHA rerequest creates the next generation (#788)."
			source:       ["e0da/tau#788"]
			history_note: ["Added in v2.4 (#788) to separate reruns from lease-reclaim epochs."]
			head:         "record"
			group:        "Process, modeling and verification"
		}
		publish_intent: {
			pref_label:   "Publish intent"
			definition:   "Durable broker outbox record committed atomically with a CI verdict and correlated to GitHub via external_id so uncertain Check Run creates reconcile without duplicates (#788)."
			source:       ["e0da/tau#788"]
			history_note: ["Added in v2.4 (#788) for broker-owned Check Run projection."]
			head:         "record"
			group:        "Process, modeling and verification"
		}
		failover_grace_window: {
			pref_label:   "Failover grace window"
			definition:   "Configured interval from a CI generation original queue time during which lower-tier workers wait before competing with active, fresh higher-tier workers, bypassed immediately when higher tiers are paused, draining, or stale (#788)."
			source:       ["e0da/tau#788"]
			history_note: ["Added in v2.4 (#788) for priority-tiered fleet CI failover."]
			head:         "gate"
			group:        "Process, modeling and verification"
		}
		ci_worker_drain: {
			pref_label:   "CI worker drain"
			definition:   "Transitional worker availability state entered on pause when a live lease is active: excludes new lease grants and unlocks lower-tier failover immediately without aborting the in-flight job (#788)."
			source:       ["e0da/tau#788"]
			history_note: ["Added in v2.4 (#788) for non-destructive workstation reservation."]
			head:         "gate"
			group:        "Process, modeling and verification"
		}
	}
	verbs: {
		get:            {kind: "standard", semantics: "Fetch one resource by exact id or key; raise NotFound if absent."}
		list:           {kind: "standard", semantics: "Enumerate resources with optional filter and pagination (limit, cursor); returns a tuple, never prints."}
		search:         {kind: "standard", semantics: "Query resources by text or predicate; returns ranked or filtered matches (an empty tuple on zero matches)."}
		create:         {kind: "standard", semantics: "Make a resource from typed input; raise Conflict if it exists."}
		update:         {kind: "standard", semantics: "Partial update (see Partial update); returns the resulting state."}
		delete:         {kind: "standard", semantics: "Remove a resource; deleting an absent one is a no-op."}
		check:          {kind: "standard", semantics: "Read-only validation returning a structured report or raising InvalidInput or Conflict."}
		watch:          {kind: "standard", semantics: "Block until something is waiting or changed, or a timeout (NotYet). Level-triggered."}
		run:            {kind: "standard", semantics: "Execute a unit of work once (a trigger, a hook, a git hook command)."}
		export:         {kind: "standard", semantics: "Write a resource or log to a durable external format. Logs export as JSONL, oldest first, through the shared log query; follow keeps streaming new entries."}
		sample:         {kind: "registered", semantics: "Record a point-in-time observation from an external source."}
		project:        {kind: "registered", semantics: "Estimate future values from recorded observations without writing."}
		status:         {kind: "registered", semantics: "Report the latest known state without writing."}
		plan:           {kind: "registered", semantics: "Compute a deterministic, side-effect-free plan or diff before applying changes."}
		apply:          {kind: "registered", semantics: "Execute an explicit saved plan after validating its inputs against current state."}
		render:         {kind: "registered", semantics: "Produce formatted bytes, text or artifacts from typed inputs (pure or template-backed)."}
		sync:           {kind: "registered", semantics: "Reconcile a target with its source idempotently; --check reports drift without writing."}
		build:          {kind: "registered", semantics: "Produce a distributable artifact from source."}
		login:          {kind: "registered", semantics: "Establish credentials; non-interactive fail-fast by default, with an optional UI callback."}
		ready:          {kind: "registered", semantics: "Move a pull request from draft to ready, once gated."}
		merge:          {kind: "registered", semantics: "Merge a pull request or stack, once gated."}
		join:           {kind: "registered", semantics: "Become a bus member."}
		leave:          {kind: "registered", semantics: "Stop being a bus member."}
		publish:        {kind: "registered", semantics: "Put a message on a topic."}
		send:           {kind: "registered", semantics: "Put a message on an address that must have a holder."}
		drain:          {kind: "registered", semantics: "Take every message waiting in an inbox, each at most once."}
		observe:        {kind: "registered", semantics: "Read actual state, reconcile with recorded state, and report drift."}
		tidy:           {kind: "registered", semantics: "Plan or apply safe cleanup of clean pushed orphans, merged-PR worktrees, and idle lanes."}
		provision:      {kind: "registered", semantics: "Plan or create a lane's worktree, branch, pane, and recorded ownership."}
		retire:         {kind: "registered", semantics: "Plan or execute handoff-first retirement of a lane and release of its resources."}
		recycle:        {kind: "registered", semantics: "Retire a lane with a handoff and provision a fresh pane for the same task."}
		control:        {kind: "registered", semantics: "Plan or send a control action (pause, answer prompt, or send text) to a lane's pane."}
		new:            {kind: "registered", semantics: "Extract a new peel branch from a spike trunk and re-base the trunk onto it."}
		fix:            {kind: "registered", semantics: "Restore review-fix paths from a spike trunk onto an existing peel branch and amend it."}
		report:         {kind: "registered", semantics: "Compute and display a read-only summary sorted by evidence."}
		answer:         {kind: "registered", semantics: "Record a decision answer on an open or preparing deck card and append to the ledger."}
		pr:             {kind: "registered", semantics: "Classify every file patch of a pull request or unified diff in parallel and route files to review."}
		batch:          {kind: "registered", semantics: "Execute a bounded parallel batch of evaluations while preserving exact input order."}
		validate:       {kind: "registered", semantics: "Validate every record in a file or store in a single pass without short-circuiting."}
		add:            {kind: "registered", semantics: "Evaluate pre-card policy gates and append a new card to a deck."}
		eval:           {kind: "registered", semantics: "Evaluate a declarative classifier task against labeled fixtures and report precision/recall calibration."}
		harvest:        {kind: "registered", semantics: "Fetch external ground-truth outcomes (e.g., GitHub PR review and test signals) and append them to the telemetry store."}
		harvest_rework: {kind: "registered", semantics: "Batch-fetch GitHub PR rework signals (pre-fix blocker fixes, post-merge fixes/reverts, linked miss issues, and matured clean merges) and append them to the telemetry store."}
		record:         {kind: "registered", semantics: "Append a manual ground-truth outcome record to the telemetry store."}
		promote_cases:  {kind: "registered", semantics: "Idempotently promote confirmed outcome-joined telemetry records into CUE eval_cases with provenance."}
		lint:           {kind: "registered", semantics: "Scan prose or source files against declarative vocabulary rules and report path:line violations."}
		calibrate:      {kind: "registered", semantics: "Compute true-probability calibration metrics and recommend min_confidence when n >= min_samples."}
		drift:          {kind: "registered", semantics: "Evaluate agreement and abstention drift between two model runs over shared artifacts."}
		explain:        {kind: "registered", semantics: "Compute a read-only explanation of a decision verdict, its deciding leaf, and audit sampling."}
		onto:           {kind: "registered", semantics: "Plan or rebase a stack branch onto a new target base after checking preconditions."}
		after_merge:    {kind: "registered", semantics: "Plan or run local-only retarget sync for upstack branches after a downstack PR merges."}
		merge_point:    {kind: "registered", semantics: "Select the highest PR in a stack whose entire downstack is green, approved, and shippable."}
		link:           {kind: "registered", semantics: "Register or display parent-child branch linkage within a stack."}
		submit:         {kind: "registered", semantics: "Submit a stack branch as a PR through the single-stack guard."}
	}
	resources: {
		bus:                {plural: "buses"}
		inbox:              {parent: "bus", plural: "inboxes"}
		wake:               {parent: "bus"}
		telemetry:          {parent: "ci", plural: "telemetry"}
		docs:               {plural: "docs"}
		index:              {parent: "docs", plural: "indexes"}
		glossary:           {parent: "docs", plural: "glossaries"}
		overlay:            {plural: "overlays"}
		pin:                {parent: "overlay"}
		maturity:           {plural: "maturity"}
		classify:           {plural: "classify"}
		classify_telemetry: {parent: "classify", plural: "classify_telemetry"}
		ci:                 {}
		subscription:       {parent: "bus"}
		state:              {parent: "bus"}
		member:             {parent: "bus"}
		connection:         {parent: "bus"}
		message:            {parent: "bus"}
		revision:           {parent: "bus"}
		trigger_run:        {parent: "bus"}
		server:             {parent: "bus"}
		check_run:          {parent: "ci"}
		migration:          {parent: "docs"}
		prose:              {parent: "docs", plural: "prose"}
		usage:              {plural: "usage"}
		mail:               {}
		hook:               {parent: "mail"}
		hook_decision:      {parent: "mail"}
		release:            {}
		formula:            {parent: "release"}
		repo:               {}
		git:                {}
		peel:               {parent: "git"}
		credential:         {parent: "git"}
		git_hook:           {parent: "repo"}
		issue_label:        {parent: "repo"}
		journal:            {}
		chatgpt:            {}
		conversation:       {parent: "chatgpt"}
		bundle:             {parent: "chatgpt"}
		session:            {parent: "chatgpt"}
		pr:                 {}
		issue:              {}
		bookkeeping:        {parent: "pr", plural: "bookkeeping"}
		context:            {parent: "pr"}
		wip:                {parent: "pr", plural: "wip"}
		review:             {parent: "pr"}
		provenance:         {parent: "pr", plural: "provenance"}
		trace:              {}
		architecture:       {}
		gate:               {}
		ladder:             {parent: "gate"}
		harness_hook:       {}
		lane:               {plural: "lanes"}
		spine:              {}
		assurance:          {plural: "assurance"}
		host:               {plural: "hosts"}
		deck:               {}
		outcome:            {parent: "classify"}
		stack:              {}
		model:              {}
		rollout:            {}
	}
	events: {
		created: semantics:   "A resource was made."
		updated: semantics:   "A resource's value changed by a partial update."
		deleted: semantics:   "A resource was removed."
		changed: semantics:   "A tracked value changed; the event carries the whole new value and its revision."
		published: semantics: "A message was put on a topic."
	}
	initialisms: {
		ADR: expands:   "Architecture Decision Record"
		TEP: expands:   "Tau Enhancement Proposal"
		CAS: expands:   "compare-and-set"
		CI: expands:    "continuous integration"
		JSONL: expands: "JSON Lines"
		KV: expands:    "key-value"
		PR: expands:    "pull request"
		URL: expands:   "Uniform Resource Locator"
		ITF: expands:   "Informal Trace Format"
		OOUX: expands:  "Object-Oriented UX"
	}
	id_prefixes: {
		member: names:        "member"
		message: names:       "message"
		revision: names:      "revision"
		trace: names:         "trace"
		hook_decision: names: "hook_decision"
		trigger_run: names:   "trigger_run"
	}
}
