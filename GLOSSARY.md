# Glossary

Canonical vocabulary for `e0da/tau` (and private overlay `e0da/theta`). Use one exact term per concept across code, ADRs, specs, and PRs.

## Code & Repository Structure

| Term | Meaning |
| :--- | :--- |
| **Substrate** | Language, runtime, or hardware accelerator chosen for work (Python, Elixir, Rust, GPU/Metal, JS, POSIX `/bin/sh`). |
| **Workspace** | Top-level runtime directory (`py/`, `ex/`, `rs/`, `js/`, `sh/`) owning shared lint, typecheck, and boundary rules. |
| **Package** | Single flat runtime-native package per workspace (e.g., `py/tau/` + `py/pyproject.toml`). Programs/CLIs are thin files under `entrypoints/` exposed in `[project.scripts]` (`tau` is the monolithic platform/governance CLI; standalone tools like `chatgpt-export` are top-level binaries). |
| **Module** | Cohesive unit inside a package following Ousterhout's deep-module principle: a narrow public interface hiding substantial internal complexity. |
| **Artifact** | Built distributable output from a package (binary, wheel, release tarball, Homebrew formula). |
| **Bundle** | Composable Homebrew meta-formula installing a curated set of artifacts for a seat or role. |
| **Private overlay** | `e0da/theta` — thin private plugin/overlay repo on top of `e0da/tau` for private software; inherits `tau` standards and consumes tag-pinned `tau` without duplicating guidance or config. Personal config and data live in `e0da/psi`. |
| **Schema / Interchange IR** | Canonical versioned schema authored in CUE (`schemas/*.cue`) and deterministically exported to JSON Schema (2020-12) Intermediate Representation (IR) for cross-runtime validation and codegen. |

## Internal Architecture Layers (Hexagonal)

Create only the layer directories a package actually uses (e.g., a pure library omits `entrypoints/`; a `script` uses no layer directories).

| Term | Meaning |
| :--- | :--- |
| **`domain/`** | Pure, data-forward business logic with zero framework or raw IO imports and no exception swallowing. |
| **`contracts/`** | Versioned schemas, public types, port interfaces, error types, and protocol definitions. |
| **`adapters/`** | Outbound IO (filesystem, network, OS, env vars, external APIs, third-party libraries, serializers) isolated behind import-fencing rules. |
| **`app/`** | Transport-agnostic, library-first application/action layer composing `adapters/` and `domain/` into resource-oriented verbs (`<resource>.<verb>`). Zero CLI/HTTP/UI formatting or `input()`/`print()`. |
| **`entrypoints/`** | Thin, declarative inbound wiring (CLI, TUI, HTTP/Phoenix, MCP, control plane) that maps commands/routes to `app/` actions, renders output, and translates `contracts/` errors to exit codes/statuses. Forbidden from importing `adapters/` directly. |
| **Boundary** | Enforced seam between layers or packages verified by import-fencing linters (`import-linter`, `boundary`, `dependency-cruiser`) or compiler visibility (`pub(crate)`). |
| **Trust boundary** | Edge where untrusted input enters a system (CLI args, HTTP/socket payloads, external APIs, config files, env vars) and is parsed once into strict domain types. |
| **Context** | Scoped, cascading runtime state (env, config, channel/flags, telemetry, IO sinks) inherited and overridable down a call subtree via the canonical `scope(...)` verb. |

## Platform & Runtime Primitives

| Term | Meaning |
| :--- | :--- |
| **Archetype** | Package complexity tier: `script` (flat POSIX/single-file), `tool` (library + CLI), or `service` (long-running app with control plane, telemetry, and channels). |
| **Env** | Sole import-fenced adapter allowed to read raw process environment variables. |
| **Config** | Synchronous, typed, hierarchical configuration queried by path with explicit precedence and consumer-injected layers. |
| **Feature flag** | Strictly boolean hierarchical toggle controlling flat `if/else` routing, optimized for deletion. |
| **Channel** | Named, cascading inheritable map of feature flags (`stable` total base → `beta` → `alpha` → dev/test overrides), supporting live switching and reactive subscriptions. |
| **Control surface** | Any explicit interface through which a human or agent invokes or observes a capability (CLI, TUI, GUI, HTTP/WebSocket, MCP, Unix socket, `mise` task, or library import). |
| **Control plane** | The composed set of control surfaces (plus live full-duplex introspection on `service` apps) that lets humans and agents operate, debug, test, and evolve a system. |
| **Control socket** | Default local Unix-domain-socket adapter implementing a `service` control plane. |
| **Resource-Oriented Design (ROD)** | Namespace-first (`<resource>.<verb>`) API organization pairing domain nouns with a shared standard verb vocabulary so actions, protocols, and UIs compose uniformly. |
| **Backing service** | External stateful resource (SQLite/Postgres, queue, object store, NAS, external API) accessed strictly through a Config-addressed adapter in `adapters/`. |
| **Telemetry** | Structured operational and CI signals: OpenTelemetry (OTel) traces/metrics and JSONL event streams. |

## Process, Modeling & Verification

| Term | Meaning |
| :--- | :--- |
| **Model** | Executable mathematical or state-machine representation verified before freezing a spec (e.g., Quint, Z3). |
| **ADR** | Architecture Decision Record linking a consequential decision, alternatives considered, and rationale to code and specs. |
| **Spec** | Behavioral specification (`docs/specs/<slug>.md`) linked to an upstream `model-*` doc and backed by an executable Gherkin `.feature` BDD file executed in `mise run test`. |
| **Governed doc** | Markdown file under `docs/` (`adr`, `spec`, `model`, `standard`, `workflow`, `principle`, `retro`) with CUE-validated YAML front matter indexed in `docs/INDEX.md`. |
| **Gate** | Automated executable check blocking non-conforming changes. |
| **Receipt** | Observable evidence attached to a PR or agent report proving a gate or principle was met. |
| **Hill-climb** | Converting any bug or agent miss into a durable regression test, lint rule, hook, or doc fix. |
| **Red-green / Green-red-green** | Causal test discipline: observe a failing test before fixing (`red-green`), or pin legacy behavior then verify breakage (`green-red-green`). |
| **Stack / Layer** | Ordered linear chain of dependent branches/PRs managed by `gh stack` (foundational at bottom, dependent above). |
| **Conformance fixture** | Language-agnostic golden input/output fixture in `schemas/conformance/` shared across runtimes to verify behavioral parity. |
| **Capability matrix** | Living table tracking which repo-wide invariants are `enforced`, `deferred`, or `n/a` across `py`, `ex`, `rs`, `js`, and `sh`. |
| **Deprecation** | Staged sunset of a public or multi-PR internal API using native markers, an AI-consumable migration note, and `ast-grep` caller auditing until callers hit zero. |
| **Two-axis review** | Independent PR review evaluating (1) spec/intent alignment and (2) repo standards, boundaries, and deep correctness. |
| **Provenance / Attestation** | Cryptographic binding (`git tag -s`, GitHub Artifact Attestations, Homebrew SHA-256) linking release tag, commit SHA, workflow run, and built artifact. |
| **Computational impedance matching** | Treating reasoning effort, execution scope, and verification depth independently—spending high reasoning at consequential boundaries and preferring fast external evidence over speculation. |

## Standard API Verb Vocabulary (`app/<resource>.<verb>`)

Use these canonical verbs across `app/` modules, protocols, and CLI subcommands before inventing new ones. Prefer `<resource>.<verb>(...)` (e.g., `conversation.search(...)`) over flat `<verb>_<resource>(...)`.

| Verb | Kind | Contract & Semantics |
| :--- | :--- | :--- |
| **`get`** | Standard | Fetch a single resource by exact ID/key; raise a typed not-found error if absent. |
| **`list`** | Standard | Enumerate resources with optional filter/pagination (`limit`, `cursor`); returns a tuple/sequence (never prints). |
| **`search`** | Standard | Query resources by text/predicate; returns ranked or filtered matches (empty tuple on zero matches). |
| **`create` / `update` / `delete`** | Standard | Mutate a resource with typed input and return the resulting state or confirmation. |
| **`check` / `verify`** | Standard | Read-only validation returning a structured report or raising a typed validation error. |
| **`plan`** | Custom | Compute a deterministic, side-effect-free execution plan or diff before applying changes. |
| **`render`** | Custom | Produce formatted bytes/text/artifacts from typed inputs (pure or template-backed). |
| **`export`** | Custom | Extract a resource (and its dependencies/assets) to an external durable format or atomic bundle. |
| **`bundle`** | Custom | Package local/captured inputs into a self-contained, immutable artifact directory or archive. |
| **`sync`** | Custom | Reconcile local and remote state idempotently. |
| **`login` / `auth`** | Custom | Establish or verify credentials/session state; non-interactive fail-fast by default, with optional UI callback for interactive flows. |
