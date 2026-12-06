# Glossary

Canonical vocabulary for `e0da/tau` (and shadow repo `e0da/theta`). Use one exact term per concept across code, ADRs, specs, and PRs.

## Code & Repository Structure

| Term | Meaning |
| :--- | :--- |
| **Substrate** | Language, runtime, or hardware accelerator chosen for work (Python, Elixir, Rust, GPU/Metal, JS, POSIX `/bin/sh`). |
| **Workspace** | Top-level runtime directory (`py/`, `ex/`, `rs/`, `js/`, `sh/`) owning shared lint, typecheck, and boundary rules. |
| **Package** | Independently dependencied, buildable, or releasable unit under `<ws>/packages/<kebab-name>/`, extracted only on the 4 forces. |
| **Module** | Cohesive deep module inside a package: narrow public API hiding complex internals. |
| **Artifact** | Built distributable output from a package (binary, wheel, release tarball, Homebrew formula). |
| **Bundle** | Composable Homebrew meta-formula installing a curated set of artifacts for a seat or role. |
| **Shadow repo** | `e0da/theta` — private software counterpart to public `e0da/tau`. |

## Internal Architecture Layers (Hexagonal)

| Term | Meaning |
| :--- | :--- |
| **`domain/`** | Pure, data-forward business logic with zero framework or raw IO imports. |
| **`contracts/`** | Versioned schemas, public types, port interfaces, error types, and protocol definitions. |
| **`adapters/`** | Import-fenced outbound IO (filesystem, network, OS, env vars, external APIs, third-party libraries, serializers). |
| **`entrypoints/`** | Thin inbound wiring (CLI, TUI, HTTP/Phoenix, MCP, control plane) owning top-level error boundaries and context setup. |
| **Boundary** | Enforced seam between layers or packages verified by lint or compiler visibility rules. |
| **Context** | Scoped, cascading runtime state (config, channel/flags, trace context, IO sinks) inherited and overridable down a call subtree. |

## Platform & Runtime Primitives

| Term | Meaning |
| :--- | :--- |
| **Archetype** | Package complexity tier: `script` (flat POSIX/single-file), `tool` (library + CLI), or `service` (long-running app with control plane, OTel, and channels). |
| **Env** | Sole import-fenced adapter allowed to read raw process environment variables. |
| **Config** | Synchronous, typed, hierarchical configuration queried by path with explicit precedence and consumer-injected layers. |
| **Feature flag** | Strictly boolean hierarchical toggle controlling flat `if/else` routing, optimized for deletion. |
| **Channel** | Named, cascading inheritable map of feature flags (`stable` total base → `beta` → `alpha` → dev/test overrides), supporting live switching and reactive subscriptions. |
| **Control surface** | Any explicit interface through which a human or agent invokes or observes a capability (CLI, TUI, GUI, HTTP/WebSocket, MCP, Unix socket, `mise` task, or library import). |
| **Control plane** | The composed set of control surfaces (plus live full-duplex introspection on `service` apps) that lets humans and agents operate, debug, test, and evolve a system. |
| **Control socket** | Default local Unix-domain-socket adapter implementing a `service` control plane. |

## Process, Modeling & Verification

| Term | Meaning |
| :--- | :--- |
| **Model** | Executable mathematical or state-machine representation verified before freezing a spec (e.g., Quint, Z3). |
| **ADR** | Architecture Decision Record linking a consequential decision, alternatives considered, and rationale to code and specs. |
| **Spec** | Behavioral specification of what a package or feature must and must not do. |
| **Gate** | Automated executable check blocking non-conforming changes. |
| **Receipt** | Observable evidence attached to a PR or agent report proving a gate or principle was met. |
| **Hill-climb** | Converting any bug or agent miss into a durable regression test, lint rule, hook, or doc fix. |
| **Red-green / Green-red-green** | Causal test discipline: observe a failing test before fixing (`red-green`), or pin legacy behavior then verify breakage (`green-red-green`). |
