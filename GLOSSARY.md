# Glossary

Canonical vocabulary for `e0da/tau`. Use one exact term per concept across code, ADRs, specs, and PRs. Sections run in the order a reader needs them: how code is shaped, how it is called, what it runs on, the bus, how it ships, and how work is checked.

## Architecture (Hexagonal)

Create only the layer directories a package actually uses (e.g., a pure library omits `entrypoints/`; a `script` uses no layer directories).

| Term | Meaning |
| :--- | :--- |
| **Layer** | One of the five hexagonal code layers below. Never a pull request (see **Stacked PR**). |
| **`domain/`** | Pure, data-forward business logic with zero framework or raw IO imports and no exception swallowing. |
| **`contracts/`** | Versioned schemas, public types, ports, error types, and protocol definitions. |
| **`adapters/`** | Outbound IO (filesystem, network, OS, env vars, external APIs, third-party libraries, serializers) isolated behind import-fencing rules. |
| **`app/`** | Transport-agnostic, library-first action layer composing `adapters/` and `domain/` into `<namespace>.<resource>.<verb>` actions. Zero CLI/HTTP/UI formatting or `input()`/`print()`. |
| **`entrypoints/`** | Thin, declarative inbound surfaces (CLI, harness hooks, TUI, HTTP, MCP, control socket) that map input to `app/` actions, render output, and translate `contracts/` errors to exit codes or statuses. Forbidden from importing `adapters/`. |
| **Port** | A `contracts/` protocol naming what `app/` needs from the outside world (e.g., `Terminal`). |
| **Driver** | One adapter implementing a port (e.g., the Rex driver of `Terminal`). Swapping drivers changes no `app/` or `domain/` code. |
| **Boundary** | Enforced seam between layers or packages verified by import-fencing linters (`import-linter`, `boundary`, `dependency-cruiser`) or compiler visibility (`pub(crate)`). |
| **Trust boundary** | Edge where untrusted input enters a system (CLI args, harness hook payloads, HTTP/socket payloads, external APIs, config files, env vars) and is parsed once into strict domain types. |
| **Context** | Scoped, cascading runtime state (env, config, channel/flags, telemetry, IO sinks) inherited and overridable down a call subtree via the canonical `scope(...)` verb. |

## API Model

| Term | Meaning |
| :--- | :--- |
| **Resource** | A singular domain noun with its own lifecycle (`conversation`, `subscription`, `state`). One module per resource in `app/`. |
| **Namespace** | A folder grouping two or more coupled resources, or resources whose nouns would collide (`chatgpt.conversation`, `bus.inbox`). One level only: `app/<namespace>/<resource>.py`. Never called a "domain". |
| **Verb** | The action on a resource, drawn only from the verb table below. A test fails when a public `app/` function's name is not a registered verb. |
| **Action** | One `<namespace>.<resource>.<verb>` function in `app/`: the unit every control surface calls. |
| **Partial update** | `update` changes only what the caller names (Google AIP-134), as a JSON Merge Patch (RFC 7396) applied to the freshly read value inside a compare-and-set loop. A non-object patch replaces the value; `null` deletes a field. Merge Patch replaces arrays whole and cannot store `null`, so a set that several writers change is never an array in a patched value: it is a map, or a resource of its own with `create`/`delete`. |
| **Log** | An append-only, time-ordered record of events a resource keeps (bus messages, state history, trigger runs, harness hook decisions, CI telemetry). Every log can be exported as JSONL. |
| **Id** | Every id is a TypeID: a type prefix, `_`, then a UUIDv7 (RFC 9562) in 26 Crockford base32 characters, such as `msg_01jf8m3t6qe8rbn7v2x4k9w0yz`. The prefix says what the id names, so a wrong-type id is refused at the trust boundary; the UUIDv7 makes it unique without coordination and ordered by creation time, so sorting by id is sorting by time and an id span is a time span. It converts losslessly to the plain UUID for systems that need one (OTel, Rex). Prefixes: `member`, `msg`, `trace`, `run` (trigger run), `hook` (hook decision), `rev` (state revision entry). Encoded and checked by `typeid-python` (TypeID spec v0.3); never hand-rolled. The trigger runner's member id is the one non-v7 suffix: a UUIDv5 derived from its host, because it must be the same on every start and stored nowhere. |
| **Log query** | The one way to select from any log, shared by every `export`: a **span** (`since`/`until` times, or `after`/`through` entry ids), a **topic** pattern, a **trace** (every entry in one trace), and an optional **jq** expression (`--jq`, run by the mise-pinned `jq` binary) applied per entry to filter, project or reshape it. Span, topic and trace run in the backing service; any other filtering is jq's job, so tau has no query language of its own. |
| **Trace** | W3C Trace Context (`traceparent`), carried by every message as the CloudEvents distributed-tracing extension and read and written only through OpenTelemetry's propagator. Every reply and trigger run continues its cause's trace, so `--trace <id>` extracts everything one event set off. tau shows a trace id as a `trace_` TypeID over the same 128 bits; a new trace's id is its root message's UUIDv7. |
| **JSONL** | JSON Lines: one JSON object per line, UTF-8, newline-terminated. The one format for streams and exported logs; each line carries a schema version (`v`). |
| **Error kind** | One of the `contracts/` error bases in the exit-code table below. Every raised error belongs to exactly one. |
| **Exit code** | The process status an entrypoint returns for an error kind. One table for all of tau. |

### Verb Table

Use the standard verbs first. A registered verb is allowed only when it names a real-world transition CRUD would hide; register it here with its semantics before using it.

| Verb | Kind | Contract & Semantics |
| :--- | :--- | :--- |
| **`get`** | Standard | Fetch one resource by exact ID/key; raise `NotFound` if absent. |
| **`list`** | Standard | Enumerate resources with optional filter/pagination (`limit`, `cursor`); returns a tuple (never prints). |
| **`search`** | Standard | Query resources by text/predicate; returns ranked or filtered matches (empty tuple on zero matches). |
| **`create`** | Standard | Make a resource from typed input; raise `Conflict` if it exists. |
| **`update`** | Standard | Partial update (see **Partial update**); returns the resulting state. |
| **`delete`** | Standard | Remove a resource; deleting an absent one is a no-op. |
| **`check`** | Standard | Read-only validation returning a structured report or raising `InvalidInput`/`Conflict`. |
| **`watch`** | Standard | Block until something is waiting or changed, or a timeout (`NotYet`). Level-triggered. |
| **`run`** | Standard | Execute a unit of work once (a trigger, a hook). |
| **`export`** | Standard | Write a resource or log to a durable external format. Logs export as JSONL, oldest first, through one shared log query (see **Log query**); `follow` keeps streaming new entries. |
| **`plan`** | Registered | Compute a deterministic, side-effect-free plan or diff before applying changes. |
| **`render`** | Registered | Produce formatted bytes/text/artifacts from typed inputs (pure or template-backed). |
| **`sync`** | Registered | Reconcile local and remote state idempotently. |
| **`build`** | Registered | Produce a distributable artifact from source. |
| **`login`** | Registered | Establish credentials; non-interactive fail-fast by default, with an optional UI callback. |
| **`ready` / `merge`** | Registered | Move a pull request through its gated transitions (draft → ready → merged). |
| **`join` / `leave`** | Registered | Become, or stop being, a bus member. |
| **`publish` / `send`** | Registered | Put a message on a topic / on an address that must have a holder. |
| **`drain`** | Registered | Take every message waiting in an inbox, each at most once. |

### Error Kinds and Exit Codes

| Exit | Error kind (`contracts/`) | Examples |
| :---: | :--- | :--- |
| `0` | — | Success; `watch` found something waiting. |
| `1` | `Failure` | Unexpected or backing-service error (NATS down, `gh` failed). |
| `2` | `InvalidInput` | Bad arguments, topic, label, config value, patch. |
| `3` | `NotYet` | `watch` timed out with nothing waiting. |
| `4` | `Conflict` | Label taken, gate refused (no current approval), stale write after retries, hop limit reached. |
| `5` | `NotFound` | No such key, doc, conversation, or address holder. |
| `6` | `AuthRequired` | Missing or expired credentials (ChatGPT, NATS, GitHub). |

### Output

Every command that returns data prints human text by default and JSON with `--json`; streams and exported logs are JSONL. Data goes to stdout; prompts, progress and errors go to stderr.

## Runtime Primitives

| Term | Meaning |
| :--- | :--- |
| **Archetype** | Package complexity tier: `script` (flat POSIX/single-file), `tool` (library + CLI), or `service` (long-running app with control plane, telemetry, and channels). |
| **Env** | Sole import-fenced adapter allowed to read raw process environment variables. |
| **Config** | Synchronous, typed, hierarchical configuration queried by path with explicit precedence and consumer-injected layers. |
| **Feature flag** | Strictly boolean hierarchical toggle controlling flat `if/else` routing, optimized for deletion. |
| **Channel** | Named, cascading inheritable map of feature flags (`stable` total base → `beta` → `alpha` → dev/test overrides), supporting live switching. Never a messaging term. |
| **Observer** | An in-process callback registered with `observe(...)` on config or a channel, called when its value changes. Never a bus subscription. |
| **Identity** | Who an action acts as. Resolved once by the entrypoint's `app/` call and passed explicitly; never read ambiently deep in `app/`. |
| **Control surface** | Any explicit interface through which a human or agent invokes or observes a capability (CLI, harness hook, TUI, GUI, HTTP/WebSocket, MCP, Unix socket, `mise` task, or library import). |
| **Control plane** | The composed set of control surfaces (plus live full-duplex introspection on `service` apps) that lets humans and agents operate, debug, test, and evolve a system. |
| **Control socket** | Default local Unix-domain-socket adapter implementing a `service` control plane, exposing the same action names as the CLI. |
| **Backing service** | External stateful resource (SQLite/Postgres, NATS, object store, NAS, external API) accessed strictly through a Config-addressed adapter in `adapters/`. |
| **Telemetry** | Structured operational and CI signals: OpenTelemetry (OTel) traces/metrics and JSONL event logs. |

## Bus

The bus is tau's cross-machine publish/subscribe system for agents and services (ADR-0006, model-0007, `docs/specs/bus.md`). Terms run from the bottom up: who takes part, how messages move, what is built on messages, then how agents notice. NATS words live only in the transport table and in `tau.adapters.bus_nats`.

### Participants

| Term | Meaning |
| :--- | :--- |
| **Host** | A machine on the tailnet, addressed by its bare hostname. Runs one leaf. Never a terminal or pane. |
| **Agent** | An LLM working in a harness session. Addressed by its member or label, never by its LLM's name. |
| **Harness** | The agent program a pane runs (Claude Code, Antigravity). Harness hooks connect it to the bus. Never an address. |
| **Pane** | One terminal pane that runs one agent session. |
| **Terminal** | Port (`contracts.terminal.Terminal`) for the program that holds panes: gives a pane's identity and shows its label. Rex is one driver. |
| **Member** | Anything that has joined the bus: a pane, a trigger runner, a script. Identified by a `member_` TypeID (a pane's wraps its terminal's id, and Rex block ids are UUIDv7; a script mints one), unique across hosts and stable for its life. Has one inbox. |
| **Label** | A unique, human-chosen name (`[a-z0-9-]+`, never containing `_`, so a label never looks like an id) a member claims at join, such as `reviewer`. Released at leave. Shown on the pane by its terminal. |

### Messages

| Term | Meaning |
| :--- | :--- |
| **Topic** | A dot-separated name messages are published on. Patterns use `*` (one token) and a trailing `>` (one or more). |
| **Reserved topic** | A topic tau owns: `member.<member-id>` and `label.<label>` (addresses), `state.<key>` (changes). |
| **Message** | One published item, as a CloudEvent (v1.0.2, structured JSON mode of the NATS binding): `id` (a `msg_` TypeID), `type` (`tau.bus.message`, `tau.bus.state.change`, `tau.bus.state.snapshot`), `source` (`/member/<member-id>`), `time`, `data`, and the extensions `topic`, `hops` and `traceparent`. No tau-specific envelope. Its topic names what it is about; where it is routed may differ (see **Snapshot**). |
| **Message log** | Every message the hub holds, in order. `bus.message.export` writes it as JSONL, one CloudEvent per line. |
| **Subscription** | A topic pattern a member listens to, held by NATS as one durable consumer, so creating or deleting it is atomic and there is no list to race over. |
| **Inbox** | Every message waiting on a member's subscriptions, kept while the member is away. Drained across its consumers in id order; a message two patterns both match is taken once. |
| **Address** | A member's reserved topics (`member.<member-id>`, `label.<label>`). Not a separate mechanism: just topics every member subscribes to. Formerly *mailbox*. |
| **Take once** | A member takes each message id at most once, even when the transport redelivers after its dedupe window (model-0007 invariant 1). |

### Tracked State

| Term | Meaning |
| :--- | :--- |
| **Key** | A named value shared across the bus, such as `pr.73.review`. |
| **Revision** | The number of a key's current value. Every write makes a new one. |
| **Compare-and-set (CAS)** | A write that lands only if the key is still at the revision the writer read. A stale writer re-reads, re-applies its partial update, and retries, so no update is lost (model-0007 invariant 2). |
| **Change** | The message published on `state.<key>` when a write changes the value: the whole new value and its revision, never the patch. A write that changes nothing publishes nothing. |
| **Snapshot** | The current value, routed to a member's own address when it subscribes to `state.<key>`, with `state.<key>` as its message topic, so a late subscriber starts current and no one else is told. |
| **History** | The log of a key's last values with their revisions. Exports as JSONL. |

### Reactions

| Term | Meaning |
| :--- | :--- |
| **Trigger** | A subscription bound to a command: each matching message runs the command with the body on stdin. |
| **Trigger runner** | The member, one per host, that runs that host's triggers, one run at a time with a timeout. Its UUID is derived from the host name (UUIDv5), so there is nothing to store. Supervised by the OS (launchd). Never a CI runner. |
| **Run log** | Each trigger run: trigger, message id, trace, start, duration, exit code, output tail. Kept in the host's leaf stream, so runs log while the hub is away, and sourced to the hub, so one export covers every host. `bus.run.export` writes it as JSONL. |
| **Hops** | How many trigger runs led to a message. A message a trigger publishes carries its parent's hops plus one. |
| **Hop limit** | The most hops a message may carry (4). A trigger never publishes past it, so trigger loops end. |

### Agent Attention

| Term | Meaning |
| :--- | :--- |
| **Harness hook** | A harness's own extension point (Claude Code `PostToolUse`/`Stop`, Antigravity `PreInvocation`/`Stop`) running `tau hook <harness>`. An entrypoint, never a git hook. Each decision (inject, block, allow) is logged to a local JSONL file on its host, never through NATS, so hooks stay fast and keep logging when the bus is down. |
| **Wake** | A hint that an inbox may have changed. May be lost; correctness never depends on it. |
| **Steering** | Delivering messages into a running turn (between tool calls) rather than queuing them for the next one. |
| **Idle gate** | A harness hook that stops an agent going idle while its inbox has messages. |
| **Lost wakeup** | Every agent idle while messages wait. The bus must make it unreachable (model-0006). Formerly *silent stop*. |

### Transport (NATS, adapter-only)

| Term | Meaning |
| :--- | :--- |
| **Hub** | The always-on NATS server every leaf links to. Holds the hub stream and the key-value buckets. |
| **Leaf** | The NATS server on each host. Local clients connect to it. Keeps accepting publishes while the hub is away. |
| **JetStream domain** | The name that keeps a leaf's streams apart from the hub's (`hub`, or the host name). Unrelated to `domain/`. |
| **Leaf stream / Hub stream** | `BUS_<jetstream-domain>` takes this host's publishes; `BUS` on the hub *sources* every leaf stream into one. The hub stream is the message log. |
| **Subject** | NATS's routing name. A message is routed on `bus.<topic>`, or on its recipient's address for a snapshot. |
| **Durable consumer** | NATS's queue for one subscription: named `<member-id>_<pattern-hash>`, filtered to its one topic pattern. |
| **KV bucket** | A hub key-value store: `bus_labels` (create claims), `bus_seen` (taken ids, 30-day TTL), `bus_state` (tracked state, history 16). |
| **Dedupe window** | How long NATS drops a repeated `Nats-Msg-Id`. Too short to rely on alone, which is why take-once keeps its own record. |
| **`nats` CLI** | The tool for anything below tau's vocabulary: streams, consumers, buckets, servers. `tau bus status` shows only members, labels, inboxes, state and triggers, and never rebuilds a NATS admin view. |

## Repository & Delivery

| Term | Meaning |
| :--- | :--- |
| **Substrate** | Language, runtime, or hardware accelerator chosen for work (Python, Elixir, Rust, GPU/Metal, JS, POSIX `/bin/sh`). |
| **Workspace** | Top-level runtime directory (`py/`, `ex/`, `rs/`, `js/`, `sh/`) owning shared lint, typecheck, and boundary rules. |
| **Package** | Single flat runtime-native package per workspace (e.g., `py/tau/` + `py/pyproject.toml`). Programs/CLIs are thin files under `entrypoints/` exposed in `[project.scripts]` (`tau` is the monolithic platform/governance CLI; standalone tools like `chatgpt-export` are top-level binaries). |
| **Module** | Cohesive unit inside a package following Ousterhout's deep-module principle: a narrow public interface hiding substantial internal complexity. |
| **Artifact** | Built distributable output from a package (binary, wheel, release tarball, Homebrew formula). |
| **Formula bundle** | Composable Homebrew meta-formula installing a curated set of artifacts for a seat or role. |
| **Overlay** | A repo, public or private, that builds on `e0da/tau` (the **base**) and may extend or override its behavior. It knows what is beneath it; tau never names it ([ADR-0001](docs/adr/0001-repo-charter-and-ecosystem.md)). The base and the overlays above it, in order, are an **overlay chain**. Never called a "layer" (a hexagonal code layer) or a "stack" (a PR stack). |
| **Schema / Interchange IR** | Canonical versioned schema authored in CUE (`schemas/*.cue`) and deterministically exported to JSON Schema (2020-12) Intermediate Representation (IR) for cross-runtime validation and codegen. |
| **Provenance / Attestation** | Cryptographic binding (`git tag -s`, GitHub Artifact Attestations, Homebrew SHA-256) linking release tag, commit SHA, workflow run, and built artifact. |
| **Deprecation** | Staged sunset of a public or multi-PR internal API using native markers, an AI-consumable migration note, and `ast-grep` caller auditing until callers hit zero. |

## Process, Modeling & Verification

| Term | Meaning |
| :--- | :--- |
| **Model** | Executable mathematical or state-machine representation verified before freezing a spec (e.g., Quint, Z3, explicit-state search). Never an LLM (say **LLM**). |
| **ADR** | Architecture Decision Record linking a consequential decision, alternatives considered, and rationale to code and specs. |
| **Spec** | Behavioral specification (`docs/specs/<slug>.md`) linked to an upstream `model-*` doc and backed by an executable Gherkin `.feature` BDD file executed in `mise run test`. |
| **Governed doc** | Markdown file under `docs/` (`adr`, `spec`, `model`, `standard`, `workflow`, `principle`, `retro`) with CUE-validated YAML front matter indexed in `docs/INDEX.md`. |
| **Gate** | Automated executable check blocking non-conforming changes. |
| **Git hook** | A gate run by git through lefthook (pre-commit, commit-msg, pre-push). Never a harness hook. |
| **GitHub review** | A review submitted on a PR as `APPROVE`, `REQUEST_CHANGES` or `COMMENT` at a head commit, from a reviewer identity other than the author. The `main` ruleset counts a current approval. Formerly *review receipt*. |
| **Miss** | A mistake a human caught that a gate should have. Each one gets a corrective action. |
| **Corrective action** | Converting a bug or miss into a durable regression test, lint rule, gate, or doc fix. Formerly *hill-climb*. |
| **Red-green / Green-red-green** | Causal test discipline: observe a failing test before fixing (`red-green`), or pin legacy behavior then verify breakage (`green-red-green`). |
| **Stack** | Ordered linear chain of dependent stacked PRs managed by `gh stack` (foundational at bottom). |
| **Stacked PR** | One pull request in a stack. Never called a "layer". |
| **Two-axis review** | Independent PR review evaluating (1) spec/intent alignment and (2) repo standards, boundaries, and deep correctness. |
| **Conformance fixture** | Language-agnostic golden input/output fixture in `schemas/conformance/` shared across runtimes to verify behavioral parity. |
| **Capability matrix** | Living table tracking which repo-wide invariants are `enforced`, `deferred`, or `n/a` across `py`, `ex`, `rs`, `js`, and `sh`. |
| **CI runner** | The GitHub Actions machine a workflow job runs on. Never a trigger runner. |
| **Computational impedance matching** | Treating reasoning effort, execution scope, and verification depth independently—spending high reasoning at consequential boundaries and preferring fast external evidence over speculation. |
