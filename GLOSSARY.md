<!-- Rendered from schemas/vocabulary.cue by `tau docs glossary render`. Edit the registry, not this file. -->

# Glossary

Canonical vocabulary for tau and its overlays. Use one exact term per concept across code, ADRs, specs, and PRs. A term is a primitive, a qualifier plus a primitive, or a domain noun (TEP-3). Sections run in the order a reader needs them: the primitives, how code is shaped, how it is called, what it runs on, the bus, how it ships, and how work is checked.

## Primitives

| Primitive | Meaning | Source |
| :--- | :--- | :--- |
| **record** | One typed, immutable entry with an id and a time. It is appended, never edited; a change is a new record that supersedes it. | Event sourcing; W3C PROV entities |
| **log** | An append-only, time-ordered sequence of records of one kind. Every log exports as JSONL. | Kreps, The Log (2013) |
| **id** | A TypeID: `<prefix>_<UUIDv7>`. The prefix is the full noun of what the id names, registered in `schemas/vocabulary.cue`. | TypeID spec v0.3; RFC 9562 |
| **digest** | The hash of exact bytes. It names content, not a location. | OCI image spec; in-toto |
| **key** | A name that addresses one value in a store or cache, such as the tracked-state key `pr.73.review`. | Key-value stores; Bazel action key |
| **subject** | What a record or verdict is about. | RDF triple subject |
| **verdict** | The outcome of judging a subject: one value from a closed set that belongs to the kind of judging. Always qualified by that kind: review verdict, test verdict, entailment verdict. | NLI labels; test verdicts |
| **store** | A durable place where records or values live, hosted by a backing service or host. Takes an explicit OntoClean role: `owner` (authority), `mirror` (replicated copy with a freshness rule), `cache` (discardable derived copy), or `outbox` (staged outbound buffer). | Data store; Guarino & Welty, OntoClean; e0da/tau#651 |
| **cache** | Values derived from a source and reused while their key is unchanged. Discardable; never the only copy. | Bazel action cache |
| **source** | What a derived thing is taken from: the code a build compiles, the store a cache copies, the document a quote cites. Kept with its digests, so the derivation can be checked. | Build and archival usage |
| **pin** | A reference fixed to one exact version: a commit, or a tool's exact version. A tag only names a pin; a pin bump moves one. | Lockfiles; TEP-2 |
| **sync** | Make a target match its source, idempotently. `--check` reports drift without writing. | Kubernetes reconcile loop |
| **run** | One execution of a named unit of work, always named by its unit: trigger run, gate run. | GitHub Actions workflow run |
| **check** | A read-only validation that ends in pass or fail, with a report. | tau verb check |
| **gate** | A check that blocks a transition (commit, push, ready, merge) until it passes. | Quality gate |
| **tier** | A class with defined criteria. CI tiers classify gate timing and budget (TEP-1), and verification tiers classify properties. | CI presubmit, postsubmit, nightly and release stages; TEP-1 |
| **owner** | The one party accountable for a named thing, always written with that thing: guarantee owner, namespace owner. | RACI accountable |
| **miss** | An escaped defect: a defect a later check or a person caught that an earlier gate should have. Its fix is a corrective action. | QA escaped defect; ISO 9001 §10.2 |
| **resource** | A singular domain noun with its own lifecycle (`conversation`, `subscription`, `state`), registered once across tau and every overlay. One module per resource in `app/`. | Google AIP-121; Google AIP-122 |
| **verb** | The action on a resource, drawn only from the verb registry. | Google AIP-131 to AIP-136 |
| **namespace** | The parent resource of a child resource (AIP-122), one level deep: `app/<namespace>/<resource>.py`. Never called a domain. | Google AIP-122 |
| **registry** | A CUE map of named entries that grows only by new entries under an owned name (TEP-2); an existing entry never changes. | CUE; TEP-2 |
| **model** | A checked formal representation of a system slice; always qualified by kind per C7 (`behavioral model`, `structural model`, `data model`, `UI model`, `assurance model`), composed into a `system model`. Never an LLM (say LLM). | guide-model-to-ship; e0da/tau#651 |

## Architecture (hexagonal)

Create only the layer directories a package actually uses (a pure library omits `entrypoints/`; a `script` uses no layer directories).

| Term | Meaning |
| :--- | :--- |
| **Layer** | One of TEP-4's six hexagonal code layers: `contracts`, `domain`, `app`, `adapters`, `composition` and `entrypoints`. Never a pull request (see Stacked PR), an overlay tier (see Ring), a model zoom level (see Level of detail), a TEP-12 STPA role (`process model`, `sensor`, `controller`, `actuator`, `adaptation`, `governor`), or a config level. |
| **`contracts/`** | The `contracts` layer: ports (Protocols), boundary types generated from CUE, error kinds and the Scope accessors. It imports nothing in tau. |
| **`domain/`** | The `domain` layer: pure, synchronous logic over contract types, with no framework or raw IO imports and no exception swallowing. It imports `contracts`. |
| **`app/`** | The `app` layer: actions, `[<namespace>.]<resource>.<verb>`, each taking the ports it needs as keyword-only parameters. No CLI, HTTP or UI formatting, and no `input()` or `print()`. It imports `domain` and `contracts`. |
| **`adapters/`** | The `adapters` layer, the hexagon's driven adapters: how tau calls out. One folder per port and one driver file each, `adapters/<port>/<driver>.py`. A driver imports `contracts` and the libraries it owns, and decides nothing. |
| **`entrypoints/`** | The `entrypoints` layer, the hexagon's driving adapters: how the outside calls in (CLI, harness hooks, git hooks, control socket, HTTP, MCP). Each parses input, calls the composition root's bound actions, renders output and maps errors to exit codes. It imports `composition` and `contracts`. |
| **Composition root** | `tau.composition`, the `composition` layer: the one package that picks a driver for each port, loads config into the Scope, and binds the drivers into the actions. Nothing else imports `adapters/`. |
| **Port** | A `contracts/` Protocol naming one capability `app/` needs from the outside world (`Terminal`, `Bus`, `Git`). Its payload types are generated from its CUE schema. |
| **Driver** | One adapter implementing one port, at `adapters/<port>/<driver>.py`, named for its technology (`rex`, `nats`, `gh`). It imports `contracts/` and the libraries it owns, and decides nothing. |
| **Conformance suite** | The checks every driver of a port and its fake must pass: `class <Port>Conformance` in `tau/testing/conformance/<port>.py`, run by one `Test<Driver><Port>` subclass per driver and by `TestFake<Port>`. An overlay runs tau's suite against its own driver (TEP-1 OV2). *Contract* names only the `contracts` layer. |
| **tau_dev** | The Python package beside `tau` that holds tau's own development tools: the architecture model's contract and layout checks, their burn-down report and the composition renderer. Nothing in `tau` imports it. |
| **Architecture registry** | `schemas/architecture.cue`: the layers and who may import whom, the ports and their drivers, the libraries each driver owns, and the programs. import-linter, CUE and the architecture tests all read it. |
| **Owned library** | A third-party or raw-IO module (`nats`, `httpx`, `os`) that exactly one driver may import. |
| **Boundary** | Enforced seam between layers or packages verified by import-fencing linters (`import-linter`, `boundary`, `dependency-cruiser`) or compiler visibility (`pub(crate)`). |
| **Trust boundary** | A credential, write-authority, harness-policy, and RLS tenant isolation boundary — and the edge where untrusted input enters a system and is parsed once into strict domain types. Distinct from `Ring` (overlay inheritance tier); zero cross-boundary GitHub writes are permitted, including code reviews. |
| **Scope** | Cascading ambient state (env, config, channel and flags, telemetry, IO sinks) that a call subtree inherits and can override through `scope(...)`. |

## API model

| Term | Meaning |
| :--- | :--- |
| **Action** | One `[<namespace>.]<resource>.<verb>` function in `app/`: the unit every control surface calls. |
| **Partial update** | `update` changes only what the caller names, as a JSON Merge Patch applied to the freshly read value inside a compare-and-set loop. A non-object patch replaces the value; `null` deletes a field. |
| **Log query** | The one way to select from any log, shared by every `export`: a span (`since`/`until` times, or `after`/`through` entry ids), a topic pattern, a trace (every entry in one trace), and an optional `jq` expression. |
| **Trace** | W3C Trace Context (`traceparent`), carried by every message as the CloudEvents distributed-tracing extension and read and written only through OpenTelemetry's propagator. Every reply and trigger run continues its cause's trace. |
| **JSONL** | JSON Lines: one JSON object per line, UTF-8, newline-terminated. The one format for streams and exported logs; each line carries a schema version (`v`). |
| **Error kind** | One of the `contracts/` error bases in the exit-code table of [api-and-entrypoints.md](docs/standards/api-and-entrypoints.md#error-kinds-and-exit-codes). Every raised error belongs to exactly one. |
| **Exit code** | The process status an entrypoint returns for an error kind. One table for all of tau, in [api-and-entrypoints.md](docs/standards/api-and-entrypoints.md#error-kinds-and-exit-codes). |

## Vocabulary

| Term | Meaning |
| :--- | :--- |
| **Primitive** | One of the words every other term is built from. A term is a primitive, a qualifier plus a primitive, or a domain noun. The primitives are registered in `schemas/vocabulary.cue`. |
| **Head noun** | A term's last word: the primitive it is. A term inherits its head noun's definition and rules (C1). |
| **Derivation** | The fixed mapping from a resource noun to every name derived from it: module, action, CLI, TypeID prefix, CUE definition, CloudEvent type, topic, collection, message (C4). |
| **Event word** | A registered past participle naming what happened to a resource (`created`, `updated`, `deleted`, `changed`). The last segment of a CloudEvent type. No event word is a resource noun. |

## Operating environment

| Term | Meaning |
| :--- | :--- |
| **Package kind** | A package's shape: `script` (flat POSIX or single file), `tool` (library and CLI) or `service` (long-running app with control plane, telemetry and channels). |
| **Process** | A deployed or running execution of a package or command, classified by kind: `invocation` (one-shot run), `daemon` (host-supervised background worker), or `service` (long-running app with a control plane). |
| **Env** | Sole import-fenced adapter allowed to read raw process environment variables. |
| **Config** | Synchronous, typed, hierarchical configuration queried by path with explicit precedence across config levels. |
| **Config level** | One of config's precedence levels (`Default`, `File`, `Env`, `Override`, `Scope`). |
| **Feature flag** | Strictly boolean hierarchical toggle controlling flat `if/else` routing, optimized for deletion. |
| **Channel** | Named, cascading inheritable map of feature flags (`stable` total base → `beta` → `alpha` → dev/test overrides), supporting live switching. Never a messaging term. |
| **Observer** | An in-process callback registered with `observe(...)` on config or a channel, called when its value changes. Never a bus subscription. |
| **Identity** | Who an action acts as. Resolved once by the entrypoint's `app/` call and passed explicitly; never read ambiently deep in `app/`. |
| **Control surface** | Any explicit interface through which a human or agent invokes or observes a capability (CLI, harness hook, TUI, GUI, HTTP/WebSocket, MCP, Unix socket, `mise` task, or library import). |
| **Control plane** | The composed set of control surfaces (plus live full-duplex introspection on `service` apps) that lets humans and agents operate, debug, test, and evolve a system. |
| **Control socket** | Default local Unix-domain-socket adapter implementing a `service` control plane, exposing the same action names as the CLI. |
| **Backing service** | External stateful resource (SQLite/Postgres, NATS, object store, NAS, external API) accessed strictly through a Config-addressed adapter in `adapters/`. |
| **Telemetry** | Structured operational and CI signals: OpenTelemetry (OTel) traces/metrics and JSONL event logs. |

## Bus participants

The bus is tau's cross-machine publish/subscribe system for agents and services (ADR-0006, model-0007, `docs/specs/bus.md`). Its sections run from the bottom up: who takes part, how messages move, what is built on messages, then how agents notice. NATS words live only in the transport section and in `tau.adapters.bus.nats`.

| Term | Meaning |
| :--- | :--- |
| **Host** | A machine on the tailnet, addressed by its bare hostname. Runs one leaf. Never a terminal or pane. |
| **Agent** | An LLM working in a harness session. Addressed by its member or label, never by its LLM's name. Narrowly scoped: `OneJev` is a System One classifier and non-LLM compute uses `compute modality`. |
| **Harness** | The agent program a pane runs (Claude Code, Antigravity). Harness hooks connect it to the bus. Never an address. |
| **Pane** | One terminal pane that runs one agent session. |
| **Terminal** | Port (`contracts.terminal.Terminal`) for the program that holds panes: gives a pane's identity and shows its label. Rex is one driver. |
| **Member** | Anything that has joined the bus: a pane, a trigger runner, a script. Identified by a `member` TypeID, unique across hosts and stable for its life. Has one inbox and one address. |
| **Label** | A unique, human-chosen name (`[a-z0-9-]+`, never containing `_`, so a label never looks like an id) a member claims at join, such as `reviewer`. Released at leave. Shown on the pane by its terminal. |

## Bus messages

| Term | Meaning |
| :--- | :--- |
| **Topic** | A dot-separated name messages are published on. Patterns use `*` (one token) and a trailing `>` (one or more). |
| **Reserved topic** | A topic tau owns, derived as `<resource>.<id-or-key>`: `member.<member-id>` and `label.<label>` (addresses), `state.<key>` (changes). |
| **Message** | One published item, as a CloudEvent (structured JSON mode of the NATS binding): `id` (a `message` TypeID), `type` (derived by C4 as `tau.bus.<resource>.<event word>`), `source` (`/member/<member-id>`), `time`, `data`, and its trace. |
| **Message log** | Every message the hub holds, in order. `bus.message.export` writes it as JSONL, one CloudEvent per line. |
| **Subscription** | A topic pattern a member listens to, held by NATS as one durable consumer, so creating or deleting it is atomic and there is no list to race over. |
| **Inbox** | Every message waiting on a member's subscriptions, kept while the member is away. Drained across its consumers in id order; a message two patterns both match is taken once. |
| **Address** | A member's reserved topics (`member.<member-id>`, `label.<label>`). Not a separate mechanism: just topics every member subscribes to. |
| **At-most-once processing** | A member takes each message id at most once, even when the transport redelivers after its dedupe window (model-0007 invariant 1). |

## Bus tracked state

| Term | Meaning |
| :--- | :--- |
| **Revision** | The number of a key's current value. Every write makes a new one. |
| **Compare-and-set (CAS)** | A write that lands only if the key is still at the revision the writer read. A stale writer re-reads, re-applies its partial update, and retries, so no update is lost (model-0007 invariant 2). |
| **Change** | The message published on `state.<key>` when a write changes the value: the whole new value and its revision, never the patch. A write that changes nothing publishes nothing. |
| **Retained value** | The current value, routed to a member's own address when it subscribes to `state.<key>`, with `state.<key>` as its message topic, so a late subscriber starts current and no one else is told. |
| **History** | The log of a key's last values with their revisions. Exports as JSONL. |

## Bus reactions

| Term | Meaning |
| :--- | :--- |
| **Trigger** | A subscription bound to a command: each matching message runs the command with the body on stdin. |
| **Trigger runner** | The member, one per host, that runs that host's triggers, one trigger run at a time with a timeout. Its UUID is derived from the host name (UUIDv5), so there is nothing to store. Supervised by the OS (`launchd`). Never a CI runner. |
| **Trigger run** | One run of a trigger's command for one message. Identified by a `trigger_run` TypeID. |
| **Trigger run log** | Each trigger run: trigger, message id, trace, start, duration, exit code, output tail. Kept in the host's leaf stream and sourced to the hub, so one export covers every host. `bus.trigger_run.export` writes it as JSONL. |
| **Hops** | How many trigger runs led to a message. A message a trigger publishes carries its parent's hops plus one. |
| **Hop limit** | The most hops a message may carry (4). A trigger never publishes past it, so trigger loops end. |

## Agent attention

| Term | Meaning |
| :--- | :--- |
| **Harness hook** | A harness's own lifecycle extension point (such as pre-tool, post-tool, or stop hooks) invoked as an entrypoint to inject context, steer, or gate an agent session. Never a git hook. |
| **Hook decision** | One harness hook's outcome (`inject`, `block` or `allow`), identified by a `hook_decision` TypeID. |
| **Wake** | A hint that an inbox may have changed. May be lost; correctness never depends on it. |
| **Steering** | Delivering messages into a running turn (between tool calls) rather than queuing them for the next one. |
| **Idle gate** | A harness hook that blocks an agent going idle while its inbox has messages. |
| **Lost wakeup** | Every agent idle while messages wait. The bus must make it unreachable (model-0006). |

## Bus transport (NATS, adapter-only)

| Term | Meaning |
| :--- | :--- |
| **Hub** | The always-on NATS server every leaf links to. Holds the hub stream and the key-value buckets. |
| **Leaf** | The NATS server on each host. Local clients connect to it. Keeps accepting publishes while the hub is away. |
| **JetStream domain** | The name that keeps a leaf's streams apart from the hub's (`hub`, or the host name). Unrelated to `domain/`. |
| **Leaf stream / Hub stream** | `BUS_<jetstream-domain>` takes this host's publishes; `BUS` on the hub sources every leaf stream into one. The hub stream is the message log. |
| **Durable consumer** | NATS's queue for one subscription: named `<member-id>_<pattern-hash>`, filtered to its one topic pattern. |
| **KV bucket** | A hub key-value store: `bus_labels` (create claims), `bus_seen` (taken ids, 30-day TTL), `bus_state` (tracked state, history 16). |
| **Dedupe window** | How long NATS drops a repeated `Nats-Msg-Id`. Too short to rely on alone, which is why at-most-once processing keeps its own record. |
| **nats CLI** | The tool for anything below tau's vocabulary: streams, consumers, buckets, servers. `tau bus status` shows only members, labels, inboxes, state and triggers, and never rebuilds a NATS admin view. |

## Agent mail

| Term | Meaning |
| :--- | :--- |
| **Mailbox** | Agent mail's store of every agent's inbox. |

## Repository and delivery

| Term | Meaning |
| :--- | :--- |
| **Workspace** | Top-level language directory (`py/`, `ex/`, `rs/`, `js/`) owning shared lint, typecheck, and boundary rules for that language and toolchain. |
| **Package** | Single flat language-native package per workspace (`py/`, `ex/`, `rs/`, `js/`), declared by its workspace manifest (`pyproject.toml`, `mix.exs`, `Cargo.toml`, `package.json`). Programs are thin files under `entrypoints/` exposed through the manifest; never a loose executable. |
| **Ring** | An overlay tier in the `tau + overlays` chain, distinct from a hexagonal code `Layer`. |
| **Module** | Cohesive unit inside a package following the deep-module principle: a narrow public interface hiding substantial internal complexity. |
| **Artifact** | Built distributable output from a package (binary, wheel, release tarball, Homebrew formula). |
| **Metapackage** | A Homebrew formula that installs a curated set of artifacts for a seat or role. |
| **Overlay** | A repo layered on tau that extends it only through tau's extension points and consumes tag-pinned tau without duplicating its guidance or config. |
| **tau + overlays** | tau as resolved from where you stand, walking up overlays bottom-up (in tau itself, it is just tau). Use `repo` to name a single repository without overlay resolution. |
| **Principal** | An authenticated actor (human sovereign, integrator app, reviewer app, or release app) holding explicit scoped capabilities inside a trust boundary, distinct from `identity`. |
| **Capability** | A Miller OCAP authority grant binding a principal to specific permitted actions on a target resource. |
| **Auto-merge pointer** | The unique open PR in a repo stack whose `base == main` and that may have GitHub `auto-merge` armed. |
| **Schema** | Canonical versioned schema authored in CUE (`schemas/*.cue`) and exported deterministically to JSON Schema 2020-12 for cross-runtime validation and code generation. |
| **Provenance / Attestation** | Cryptographic binding (`git tag -s`, GitHub Artifact Attestations, Homebrew SHA-256) linking release tag, commit SHA, workflow run, and built artifact. |
| **Deprecation** | Staged sunset of a public or multi-PR internal API using native markers, an AI-consumable migration note, and `ast-grep` caller auditing until callers hit zero. |

## Process, modeling and verification

| Term | Meaning |
| :--- | :--- |
| **Verification tiers** | Property classes that determine which evidence kinds apply: structural and policy contracts, behavioral state machines, unbounded proofs, acceptance, and code-level falsification. |
| **Evidence kinds** | Forms of verification recorded for an obligation, such as an ITF replay, a Lean 4 proof, a characterization test, or a drift check. |
| **Behavioral model** | Executable state-machine or temporal model verified before freezing a spec (Quint with the Rust evaluator or Apalache). |
| **Structural model** | Checked representation of layers, ports, drivers, boundaries, and programs (such as `schemas/architecture.cue`). |
| **Data model** | Checked representation of domain types, records, schemas, and invariants (such as `schemas/*.cue`). |
| **UI model** | Checked representation of UI objects, concepts, design tokens, and layout primitives (such as `schemas/ui.cue` and `schemas/design_tokens.cue`). |
| **Assurance model** | Checked representation of verification gates, truth labels, calibration rules, and graduation criteria (such as `schemas/assurance.cue`). |
| **System model** | The composed set of behavioral, structural, data, UI, and assurance models describing a system across its levels of detail. |
| **Level of detail** | Zoom level in a system model (for example, C4 system context view, container, component, or code view), distinct from a hexagonal code `Layer`. |
| **PR record** | Durable point-in-time provenance record of a pull request's reviewed heads, check outcomes, and review verdicts. |
| **ADR** | Architecture Decision Record linking a consequential decision, alternatives considered, and rationale to code and specs. |
| **TEP** | Tau Enhancement Proposal: a governed design doc for a change that spans the repo. |
| **Spec** | Behavioral specification (`docs/specs/<slug>.md`) linked to an upstream model doc and backed by an executable Gherkin `.feature` file run in `mise run test`. |
| **Governed doc** | Markdown file under `docs/` with CUE-validated YAML front matter, indexed in `docs/INDEX.md`. |
| **Guide** | Governed doc (`docs/guides/<slug>.md`, kind `guide`) that says how to do a recurring piece of work, step by step. "Workflow" keeps its GitHub Actions sense. |
| **Standard** | Governed doc (`docs/standards/<slug>.md`, kind `standard`) that sets a rule code or docs must meet, and how it is checked. |
| **Principle** | Governed doc (`docs/principles/<slug>.md`, kind `principle`) that names a reason to prefer one choice over another. Cited by name where it changed a decision. |
| **GitHub issue** | A record filed in the owning repository. Its GitHub labels record its classification. |
| **GitHub issue label** | Repository metadata with a name, RGB color, and description that GitHub can attach to issues for filtering. |
| **Git hook** | A gate run by git through lefthook (`pre-commit`, `commit-msg`, `pre-push`). Each command runs through `tau repo git-hook run`. Never a harness hook. |
| **Review** | A GitHub pull request review: an author, a `commit_id` and a review verdict. GitHub is the authority; tau may maintain a mirror of `PR record`s with an explicit freshness rule. |
| **Review verdict** | A review's outcome, one of GitHub's review states: `APPROVED`, `CHANGES_REQUESTED`, `COMMENTED` or `DISMISSED`. GitHub's field name, `state`, stays inside the forge adapter (C9). |
| **ITF** | Informal Trace Format: JSON trace interchange format emitted by Quint (`--out-itf`) and Apalache encoding state-machine executions (`#meta`, `vars`, `states`) for deterministic replay against implementations. |
| **ITF replay driver** | Executable test registered in `schemas/models.cue` `itf_drivers` that runs a Quint model to produce live ITF traces and replays every step against the pure-domain implementation to verify conformance. |
| **Quint** | Executable specification language with Rust and TypeScript simulators plus Apalache symbolic backend used to model state machines, test invariants, and emit ITF traces. |
| **Apalache** | SMT-backed bounded symbolic model checker for TLA+ and Quint specifications; only Apalache-checked models earn `verified` status, whereas `quint run` random simulation is `simulated`. |
| **Seeded defect** | Deliberately broken model action in `*_defects.qnt` paired with one or more invariants to prove each invariant is non-vacuous and catches that failure mode. |
| **Progress witness** | Negated-goal invariant in a Quint model whose violation proves a guarded or mitigated system still reaches useful completed states rather than satisfying safety by deadlocking. |
| **Fault-containment proof** | Three-part Quint verification proving an anticipated fault breaks an invariant unguarded, the same fault with a routing guard preserves the invariant, and a progress witness remains reachable. |
| **Compute modality** | Execution mechanism assigned to a step or port (`deterministic`, `formal`, `stochastic`, `perceptual_s1`, `generative_s2`, `specialized_api`, `human`), tracked on `miss` issues when routing to the wrong modality creates a bottleneck. |
| **Capability request** | Async, low-friction request filed by a session for a missing workspace affordance, triaged and clustered before entering the full-fidelity build, review, and release pipeline with milestone notifications on `tau bus`. Distinct from an OCAP `Capability` grant. |
| **Overlay pin** | Exact lockfile commit of the repository beneath an overlay in the overlay chain (optionally named by a release tag), governing which capabilities and CI workflows that overlay has adopted. |
| **Approval** | A review whose verdict is `APPROVED`, by someone other than the pull request's author, kept current while its change kind to the head is not `REWORK`. |
| **Change kind** | Gerrit's classification of how a commit differs from a reviewed one: `NO_CHANGE`, `NO_CODE_CHANGE`, `TRIVIAL_REBASE` or `REWORK`. On a stacked pull request, tau's gate tells `REWORK` from the rest by comparing `git patch-id --verbatim`. |
| **Nit** | A non-blocking review finding, filed as a `nit` issue. A review ranks each finding Blocker or Nit. |
| **Gate run** | One run of a gate at a tier. Its record is a gate run record. |
| **Operator** | The person who runs tau and controls its stores and config. |
| **Maintainer** | The person who approves and merges a change (GitHub's word). |
| **Corrective action** | Converting a bug or miss into a durable regression test, lint rule, gate, or doc fix. |
| **Red-green / Green-red-green** | Causal test discipline: observe a failing test before fixing (`red-green`), or pin legacy behavior then verify breakage (`green-red-green`). |
| **Trunk** | The branch everything merges into. |
| **Stack** | An ordered linear chain of dependent stacked PRs, each based on the one below; foundations at the bottom. |
| **Stacked PR** | One pull request in a stack, called a branch (the gh stack and Graphite term). Never called a layer: a layer is an architecture layer (TEP-4). |
| **Downstack / upstack** | The stacked PRs below (downstack) or above (upstack) a given stacked PR. |
| **Restack** | Rebase the stacked PRs above onto their new parent; done by the tool or the stack service, never by hand after a merge below. |
| **Shippable** | Merging it leaves trunk working and it stands alone for users and reviewers. |
| **Merge point** | The stacked PR on which the maintainer sets auto-merge; everything at and below it merges together. It is the highest stacked PR whose downstack is reviewed, green, QA'd and shippable. |
| **Auto-merge** | GitHub's setting that merges a pull request automatically once its requirements pass; set only by the maintainer. |
| **Spike** | A branch off trunk holding the whole feature end to end, rough; kept and stabilized rather than thrown away. Starts as a walking skeleton. |
| **Peel** | Lift a piece of a spike that has reached quality into a stacked PR off trunk. Delivery sense only; moving a responsibility to a fresh agent is hand off. |
| **Rebase the spike / drop out** | After a peel merges (or onto the peeled stack's tip), rebase the spike so merged pieces drop out. |
| **Two-axis review** | Independent PR review evaluating (1) spec/intent alignment and (2) repo standards, boundaries, and deep correctness. |
| **Conformance fixture** | Language-agnostic golden input/output fixture in `schemas/conformance/`, shared across runtimes to verify behavioral parity, or a valid or refused document for a schema. |
| **Support matrix** | Living table tracking which repo-wide invariants are enforced, deferred, or n/a across each runtime. |
| **CI runner** | The GitHub Actions machine a workflow job runs on. Never a trigger runner. |
| **Risk-proportionate effort** | Spending reasoning effort, execution scope and verification depth in proportion to risk: high at consequential boundaries, and fast external evidence over speculation. |
| **Review group** | Typed named set of principals sharing a review role (`member_kind`, `trust_boundary`), declared independently of transition rules. |
| **Review quorum** | Minimum count of distinct, non-author current-head approvals required from a review group to satisfy a policy slot. |
| **Transition policy** | Declarative rule set specifying the review quorums and gates required to advance a pull request (`draft_to_ready` or `ready_to_merge`). |
| **Fixup commit** | Additive commit pushed onto a Draft pull request branch to address review findings without amending away reviewed heads (#637, #772). |
| **Open feedback** | Any unresolved review thread, active `CHANGES_REQUESTED` review, untracked finding, or unresolved decision-scorecard blocker that prevents a Draft pull request from advancing to Ready. |
| **Rollout stage** | Ordered deployment wave (such as stage 1 control plane, stage 2 fleet hosts, or stage 3 downstream overlay pins) whose targets may advance only after every prior stage is healthy on the same release (#780). |
| **Last known good** | The highest-versioned attested release that passed a target health probe and was committed as the safe rollback anchor (#780). |
| **Release quarantine** | Durable blocklist entry recorded for a release version after a failed health probe so pull reconcilers refuse to retry that version until a newer release is published (#780). |
| **Health-gated rollback** | Automatic restoration of a rollout target to its last known good version whenever the post-switch health probe fails for a candidate release (#780). |
| **Rollout target** | Declared fleet component (control plane, fleet host, or downstream overlay pin) assigned to a rollout stage, channel, artifact kind, trust boundary, and health probe (#780). |
| **CI worker pool** | Trust-boundary-scoped fleet of priority-tiered CI workers executing private-repository checks under a dedicated CI GitHub App principal (#788). |
| **Lease epoch** | Monotonically increasing fencing token issued on each CI job lease grant, distinct from rerun generation, so expired or reclaimed lease holders cannot commit stale verdicts (#788). |
| **Rerun generation** | Sequential attempt generation for a CI job key, where duplicate push and pull request deliveries upsert generation 1 and each authenticated same-SHA rerequest creates the next generation (#788). |
| **Publish intent** | Durable broker outbox record committed atomically with a CI verdict and correlated to GitHub via external_id so uncertain Check Run creates reconcile without duplicates (#788). |
| **Failover grace window** | Configured interval from a CI generation original queue time during which lower-tier workers wait before competing with active, fresh higher-tier workers, bypassed immediately when higher tiers are paused, draining, or stale (#788). |
| **CI worker drain** | Transitional worker availability state entered on pause when a live lease is active: excludes new lease grants and unlocks lower-tier failover immediately without aborting the in-flight job (#788). |

## Classification and telemetry

| Term | Meaning |
| :--- | :--- |
| **OneJev** | Local single-pass calibrated System One classifier invoked via `qev`. |
| **Noul** | TypeSafe System One binary question primitive (`noul`) returning `p_yes` in `[0, 1]` and confidence `max(p_yes, 1 - p_yes)`. |
| **Choice** | TypeSafe System One categorical question primitive (`choice`) over disjoint class labels returning per-label probabilities and uniform-rescaled confidence `(max(p) - 1/k) / (1 - 1/k)`. |
| **Score** | TypeSafe System One ordinal question primitive (`score`) over ordered levels `0..k-1` returning `expected_score` and center-MAD confidence normalized against `center = (k - 1) / 2`. |
| **Abstain** | Closed-set classification outcome emitted when confidence is strictly below `min_confidence`, routing the subject to human review or fallback. |
| **Calibration** | Measured alignment between predicted probabilities and observed outcomes (precision, recall, ECE, and Brier score) over labelled evaluation cases. |
| **Classification verdict** | The judged output of a classification question: predicted class label or `abstain`, confidence in `[0, 1]`, and raw probability distribution. |
| **Outcome** | Observed ground-truth result (GitHub review verdict, merged test presence, or manual correction) joined to a classification telemetry record within the same `cache_scope`. |
| **Question bundle** | A multi-question `/v1/systemone` request evaluated over one shared classification input in exact declared question order. |
| **Classification input** | The structured payload evaluated by a classifier (named `state` on the `/v1/systemone` wire; qualified in prose so `state` remains reserved for bus tracked state). |
| **Class label** | One named option in a `choice` or `score` classification task (qualified in prose so `label` remains distinct from bus labels and GitHub issue labels). |
| **Decision graph** | A directed graph of small reliable decision nodes connected by decision edges to terminal decisions or human review; today's ladder (a line) and per-file question bundle (one call) are its two simplest cases (distinct from a ladder `rung` and terminal `route`). |
| **Decision node** | One unit of work in a decision graph: a single System One question (`question_id`), deterministic check, or heuristic, scored and calibrated on its own (distinct from a ladder `rung`). |
| **Decision edge** | A directed transition out of a decision node, chosen by answer and confidence, leading to another decision node, a terminal decision, or human review (distinct from a terminal `route`). |
| **Decision leaf** | An atomic node in a decision graph (a System One question, deterministic check, heuristic, or human reviewer) returning a 3-valued verdict (`pass`, `fail`, or `abstain`) with `#598`-grounded confidence/probability metadata and evidence (distinct from a ladder `rung` and terminal `route`). |
| **Decision combinator** | A pure composition operator (`all`, `any`, `k-of-n`, `sequence`, `branch`, `map`, `fallback`) combining 3-valued verdicts from decision leaves or subgraphs under Strong Kleene (`K_3`) and selective-functor laws (distinct from a ladder `rung` and terminal `route`). |
| **Truth label** | Outcome-grounded defect signal from production bugs, reverts, fix PRs, miss issues, review defects found, or human UAT (`#TruthLabelKind`) used to evaluate assurance gates; distinct from advisory diagnostic labels. |
| **Diagnostic label** | Diagnostic outcome or agreement signal (`#DiagnosticLabelKind`: `agreement_l3_l4`, `review_clean`, `randomized_audit`) tracked for monitoring; cannot satisfy `enforcing` graduation or substitute for FNR truth labels (distinct from `evidence_producers` such as CI checks or classifiers). |
| **Assurance control loop** | TEP-12 advisory-first verification loop combining `schemas/assurance.cue`, mandatory cheap baselines, PR-cluster bootstrap evaluation, and explicit graduation gates. |

## UI and design system

| Term | Meaning |
| :--- | :--- |
| **Design token** | Semantic UI visual value — color, spacing, radius, or typography — defined in `schemas/design_tokens.cue` and compiled deterministically into `tokens.css`. |
| **Layout primitive** | Closed structural composition component — `stack`, `cluster`, `sidebar`, `split`, `grid`, `panel`, or `inset` — declared in `schemas/design_tokens.cue` and enforced for bounded nesting depth. |
| **OOUX** | Object-Oriented UX: modeling shared domain objects, attributes, relations, and affordances in `schemas/ui.cue` before building views. |
| **UI concept** | Independent reusable behavioral unit, following Daniel Jackson's Concept Design, bound in `schemas/ui.cue` to a formal model in `schemas/models.cue`. |
| **Design gap** | Sanctioned gap record (planned `design-gap` issue kind under #638) filed when the closed UI boundary lacks a needed affordance or primitive, instead of bypassing policy with raw styles. |

## Resources

| Resource | Namespace | Collection |
| :--- | :--- | :--- |
| `bus` | — | `buses` |
| `inbox` | `bus` | `inboxes` |
| `telemetry` | `ci` | `telemetry` |
| `docs` | — | `docs` |
| `index` | `docs` | `indexes` |
| `glossary` | `docs` | `glossaries` |
| `overlay` | — | `overlays` |
| `maturity` | — | `maturity` |
| `classify` | — | `classify` |
| `classify_telemetry` | `classify` | `classify_telemetry` |
| `wake` | `bus` | `wakes` |
| `pin` | `overlay` | `pins` |
| `ci` | — | `cis` |
| `subscription` | `bus` | `subscriptions` |
| `state` | `bus` | `states` |
| `member` | `bus` | `members` |
| `connection` | `bus` | `connections` |
| `message` | `bus` | `messages` |
| `revision` | `bus` | `revisions` |
| `trigger_run` | `bus` | `trigger_runs` |
| `server` | `bus` | `servers` |
| `check_run` | `ci` | `check_runs` |
| `migration` | `docs` | `migrations` |
| `prose` | `docs` | `prose` |
| `usage` | — | `usage` |
| `mail` | — | `mails` |
| `hook` | `mail` | `hooks` |
| `hook_decision` | `mail` | `hook_decisions` |
| `release` | — | `releases` |
| `formula` | `release` | `formulas` |
| `repo` | — | `repos` |
| `git` | — | `gits` |
| `peel` | `git` | `peels` |
| `credential` | `git` | `credentials` |
| `git_hook` | `repo` | `git_hooks` |
| `issue_label` | `repo` | `issue_labels` |
| `journal` | — | `journals` |
| `chatgpt` | — | `chatgpts` |
| `conversation` | `chatgpt` | `conversations` |
| `bundle` | `chatgpt` | `bundles` |
| `session` | `chatgpt` | `sessions` |
| `pr` | — | `prs` |
| `issue` | — | `issues` |
| `bookkeeping` | `pr` | `bookkeeping` |
| `context` | `pr` | `contexts` |
| `wip` | `pr` | `wip` |
| `review` | `pr` | `reviews` |
| `provenance` | `pr` | `provenance` |
| `trace` | — | `traces` |
| `architecture` | — | `architectures` |
| `gate` | — | `gates` |
| `ladder` | `gate` | `ladders` |
| `harness_hook` | — | `harness_hooks` |
| `lane` | — | `lanes` |
| `spine` | — | `spines` |
| `assurance` | — | `assurance` |
| `host` | — | `hosts` |
| `deck` | — | `decks` |
| `outcome` | `classify` | `outcomes` |
| `stack` | — | `stacks` |
| `model` | — | `models` |
| `rollout` | — | `rollouts` |

## Verbs

Use the standard verbs first. A registered verb is allowed only when it names a real-world transition CRUD would hide; register it in `schemas/vocabulary.cue` with its semantics before using it.

| Verb | Kind | Semantics |
| :--- | :--- | :--- |
| `get` | Standard | Fetch one resource by exact id or key; raise NotFound if absent. |
| `list` | Standard | Enumerate resources with optional filter and pagination (limit, cursor); returns a tuple, never prints. |
| `search` | Standard | Query resources by text or predicate; returns ranked or filtered matches (an empty tuple on zero matches). |
| `create` | Standard | Make a resource from typed input; raise Conflict if it exists. |
| `update` | Standard | Partial update (see Partial update); returns the resulting state. |
| `delete` | Standard | Remove a resource; deleting an absent one is a no-op. |
| `check` | Standard | Read-only validation returning a structured report or raising InvalidInput or Conflict. |
| `watch` | Standard | Block until something is waiting or changed, or a timeout (NotYet). Level-triggered. |
| `run` | Standard | Execute a unit of work once (a trigger, a hook, a git hook command). |
| `export` | Standard | Write a resource or log to a durable external format. Logs export as JSONL, oldest first, through the shared log query; follow keeps streaming new entries. |
| `sample` | Registered | Record a point-in-time observation from an external source. |
| `project` | Registered | Estimate future values from recorded observations without writing. |
| `status` | Registered | Report the latest known state without writing. |
| `plan` | Registered | Compute a deterministic, side-effect-free plan or diff before applying changes. |
| `apply` | Registered | Execute an explicit saved plan after validating its inputs against current state. |
| `render` | Registered | Produce formatted bytes, text or artifacts from typed inputs (pure or template-backed). |
| `sync` | Registered | Reconcile a target with its source idempotently; --check reports drift without writing. |
| `build` | Registered | Produce a distributable artifact from source. |
| `login` | Registered | Establish credentials; non-interactive fail-fast by default, with an optional UI callback. |
| `ready` | Registered | Move a pull request from draft to ready, once gated. |
| `merge` | Registered | Merge a pull request or stack, once gated. |
| `join` | Registered | Become a bus member. |
| `leave` | Registered | Stop being a bus member. |
| `publish` | Registered | Put a message on a topic. |
| `send` | Registered | Put a message on an address that must have a holder. |
| `drain` | Registered | Take every message waiting in an inbox, each at most once. |
| `observe` | Registered | Read actual state, reconcile with recorded state, and report drift. |
| `tidy` | Registered | Plan or apply safe cleanup of clean pushed orphans, merged-PR worktrees, and idle lanes. |
| `provision` | Registered | Plan or create a lane's worktree, branch, pane, and recorded ownership. |
| `retire` | Registered | Plan or execute handoff-first retirement of a lane and release of its resources. |
| `recycle` | Registered | Retire a lane with a handoff and provision a fresh pane for the same task. |
| `control` | Registered | Plan or send a control action (pause, answer prompt, or send text) to a lane's pane. |
| `new` | Registered | Extract a new peel branch from a spike trunk and re-base the trunk onto it. |
| `fix` | Registered | Restore review-fix paths from a spike trunk onto an existing peel branch and amend it. |
| `report` | Registered | Compute and display a read-only summary sorted by evidence. |
| `answer` | Registered | Record a decision answer on an open or preparing deck card and append to the ledger. |
| `pr` | Registered | Classify every file patch of a pull request or unified diff in parallel and route files to review. |
| `batch` | Registered | Execute a bounded parallel batch of evaluations while preserving exact input order. |
| `validate` | Registered | Validate every record in a file or store in a single pass without short-circuiting. |
| `add` | Registered | Evaluate pre-card policy gates and append a new card to a deck. |
| `eval` | Registered | Evaluate a declarative classifier task against labeled fixtures and report precision/recall calibration. |
| `harvest` | Registered | Fetch external ground-truth outcomes (e.g., GitHub PR review and test signals) and append them to the telemetry store. |
| `harvest_rework` | Registered | Batch-fetch GitHub PR rework signals (pre-fix blocker fixes, post-merge fixes/reverts, linked miss issues, and matured clean merges) and append them to the telemetry store. |
| `record` | Registered | Append a manual ground-truth outcome record to the telemetry store. |
| `promote_cases` | Registered | Idempotently promote confirmed outcome-joined telemetry records into CUE eval_cases with provenance. |
| `lint` | Registered | Scan prose or source files against declarative vocabulary rules and report path:line violations. |
| `calibrate` | Registered | Compute true-probability calibration metrics and recommend min_confidence when n >= min_samples. |
| `drift` | Registered | Evaluate agreement and abstention drift between two model runs over shared artifacts. |
| `explain` | Registered | Compute a read-only explanation of a decision verdict, its deciding leaf, and audit sampling. |
| `onto` | Registered | Plan or rebase a stack branch onto a new target base after checking preconditions. |
| `after_merge` | Registered | Plan or run local-only retarget sync for upstack branches after a downstack PR merges. |
| `merge_point` | Registered | Select the highest PR in a stack whose entire downstack is green, approved, and shippable. |
| `link` | Registered | Register or display parent-child branch linkage within a stack. |
| `submit` | Registered | Submit a stack branch as a PR through the single-stack guard. |

## Event words

| Event word | Semantics |
| :--- | :--- |
| `created` | A resource was made. |
| `updated` | A resource's value changed by a partial update. |
| `deleted` | A resource was removed. |
| `changed` | A tracked value changed; the event carries the whole new value and its revision. |
| `published` | A message was put on a topic. |

## Initialisms

| Initialism | Expands to |
| :--- | :--- |
| ADR | Architecture Decision Record |
| TEP | Tau Enhancement Proposal |
| CAS | compare-and-set |
| CI | continuous integration |
| JSONL | JSON Lines |
| KV | key-value |
| PR | pull request |
| URL | Uniform Resource Locator |
| ITF | Informal Trace Format |
| OOUX | Object-Oriented UX |

## Retired words

A retired word fails the glossary lint anywhere outside a Markdown blockquote. A pattern is a regular expression for a word with a second, retired sense.

| Word or pattern | Use |
| :--- | :--- |
| tau.bootstrap | Composition root |
| tau/bootstrap | Composition root |
| bootstrap layer | Composition root |
| bootstrap:render | Composition root |
| import bootstrap | Composition root |
| contract suite | Conformance suite |
| contract suites | Conformance suite |
| contract test | Conformance suite |
| contract tests | Conformance suite |
| tau.testing.contracts | Conformance suite |
| testing/contracts | Conformance suite |
| tau_lint | tau_dev |
| config layer | Config level |
| config tier | Config level |
| take once | At-most-once processing |
| take-once | At-most-once processing |
| silent stop | Lost wakeup |
| substrate | Workspace |
| formula bundle | Metapackage |
| private overlay | Overlay |
| effective tau | tau + overlays |
| interchange IR | Schema |
| workflow doc | Guide |
| review receipt | Review |
| hill-climb | Corrective action |
| capability matrix | Support matrix |
| computational impedance matching | Risk-proportionate effort |
| `(?<!trigger )(?<!gate )\brun logs?\b` | trigger run log or gate run log |
| `\bNATS subjects?\b` | the NATS sense stays inside adapters/bus/nats.py (C9); elsewhere say topic |
| `\b(review )?receipts?\b` | review (GitHub keeps it); a judged result outside a pull request is a verdict record |
| `\btier run\b` | gate run |
| `\brun_[0-9a-z]{26}\b` | the trigger_run TypeID prefix |
| `\bconfig tiers?\b` | config level |
| `\b(complexity\|package) tiers?\b` | package kind |
| `\bhuman owner\b` | maintainer |
| `(?i)\b(LLM\|foundation) models?\b` | LLM |
| `(?i)\b(hand-written\|standalone) Z3 (proofs?\|models?\|tests?)\b` | Quint models or targeted Lean proofs |
| `\bconfig layers?\b` | config level |
| `\bmax_layer_lines\b` | max_pr_lines |
| `\b(bus\|member'?s?) mailbox(es)?\b` | address (a member's reserved topics) |
| `effective tau` | tau + overlays (rejected alternative) |
| `\b(stack\|downstack\|upstack) layers?\b` | branch |
| `(?i)\bOneJev\b[^.\n]{0,40}\b(LLM\|chatbot)\b\|\b(LLM\|chatbot)\b[^.\n]{0,40}\bOneJev\b` | OneJev (a local System One classifier) |
