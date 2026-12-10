---
id: tep-0004
kind: tep
status: accepted
title: Architecture Model
applies_to: repo
depends_on:
  - tep-0000
  - tep-0001
  - tep-0002
  - tep-0003
  - adr-0003
  - standard-api-and-entrypoints
occurrences:
  - date: 2026-12-10
    ref: py/pyproject.toml (import-linter contracts)
    note: "app/ imports adapters directly (18 imports from 15 adapter modules), so every action builds its own drivers and a test can only swap one through keyword parameters every caller sees (pr.ready's gh and patches)."
  - date: 2026-12-10
    ref: py/tau/adapters/
    note: "Adapters run domain logic (11 imports of tau.domain), for example config precedence and Homebrew formula rendering, so a driver swap would have to re-implement decisions."
  - date: 2026-12-10
    ref: py/pyproject.toml (import-linter contracts)
    note: "Three one-off fences (os only in env, env only from config, the Rex driver only from app.bus) each guard one case of a rule nobody wrote down: only the composition root picks a driver."
  - date: 2026-12-10
    ref: py/tau/adapters/control_socket.py
    note: "The control socket, an inbound surface, lives in adapters/, the outbound layer."
check: mise run boundaries
glossary:
  - term: Composition root
    definition: "tau.composition, the composition layer: the one package that picks a driver for each port, loads config into the Context, and binds the drivers into the actions. Nothing else imports adapters/."
  - term: Port
    definition: "A contracts/ Protocol naming one capability app/ needs from the outside world (Terminal, Bus, Git). Its payload types are generated from its CUE schema."
  - term: Driver
    definition: "One adapter implementing one port, at adapters/<port>/<driver>.py, named for its technology (rex, nats, gh). It imports contracts/ and the libraries it owns, and decides nothing."
  - term: Architecture registry
    definition: "schemas/architecture.cue: the layers and who may import whom, the ports and their drivers, the libraries each driver owns, and the programs. import-linter, CUE and the architecture tests all read it."
  - term: Owned library
    definition: "A third-party or raw-IO module (nats, httpx, os) that exactly one driver may import."
makes_stale:
  - adr-0003
  - standard-api-and-entrypoints
  - standard-testing-and-ci
  - tep-0001
---

# TEP-0004: Architecture Model

> Terms updated by TEP-0003 (#209): `pr.ready_pr_guarded` → `pr.ready`, `merge_stack_guarded` → `pr.merge`.

## Summary

This TEP models the code tau needs before it is built, so each new module has a place already. It is meant to be revisited as the code grows. It fixes six layers and who may import whom, puts all driver selection in one **composition root**, gives each port and driver a derived path, and records all of it in a CUE **architecture registry**. One import-linter contract type reads the registry and replaces today's nine hand-written contracts. Overlays extend the registry the way TEP-0002 extends any registry: they add ports, drivers and programs. The layers are a constraint, and no overlay can change them.

It carries out TEP-0001's conformance guarantee C4 ("layering, fences, naming and patterns hold"), and it uses TEP-0003's derivation for every name.

## Motivation

Each failure below is in `occurrences`. To measure the target, write the contracts **The check** derives into a TOML file, one `forbidden` contract per layer with `allow_indirect_imports = true` (leave out `composition`, which doesn't exist yet), and run `uv --directory py run lint-imports --no-cache <file>`. On this TEP's base, the PR gate redesign at `5953ba8`, that reports 38 broken imports: 18 from `app/` into 15 adapter modules, 11 from `adapters/` into `domain/`, and 9 from `entrypoints/` into `app/`.

1. **`app/` is the composition root by accident.** It imports 15 adapter modules (18 imports). Every action builds its own drivers, so a test replaces one only through keyword parameters every caller sees (`pr.ready`'s `gh` and `patches`).
2. **Adapters decide things.** 11 imports from `adapters/` into `domain/`: config precedence is merged in the config adapter, and the Homebrew formula is rendered in the release adapter. A driver swapped in under TEP-0002 would have to repeat that logic, and a conformance suite can't tell whether it did.
3. **Fences are cases, not a rule.** `os` only in `adapters.env`, `adapters.env` only from `adapters.config`, and `adapters.terminal_rex` only from `app.bus` are three special cases of one missing rule: only the composition root picks drivers, and each library has one owner.
4. **An inbound surface in the outbound layer.** `adapters/control_socket.py` serves requests. The glossary calls a control socket an entrypoint.

## Requirements

- **REQ-1** Every module has a layer, and its imports obey the layer table.
- **REQ-2** Exactly one module picks drivers: the composition root.
- **REQ-3** Every name in the layout is derived (TEP-0003 C4): from a resource noun for actions, and from a port and a driver for adapters.
- **REQ-4** The model is data (CUE), and every check reads it. Nothing restates it by hand.
- **REQ-5** The model holds in every runtime (`py/` now; `ex/`, `rs/`, `js/` later), with each runtime's own fence tool reading the same table.
- **REQ-6** Overlays add ports, drivers and programs. They never change the layers, which are a TEP-0002 constraint.
- **REQ-7** No shims: the move happens in one stack.

## Layers

```text
            entrypoints ──► composition ──► app ──► domain ──► contracts
                                 │                                 ▲
                                 └──────────► adapters ────────────┘
```

| Layer | Holds | May import |
| :--- | :--- | :--- |
| `contracts/` | Ports (Protocols), boundary types generated from CUE, error kinds, the Context accessors | nothing in tau |
| `domain/` | Pure, synchronous logic over contract types | `contracts` |
| `app/` | Actions, `<ns>.<resource>.<verb>`. Each takes the ports it needs as keyword-only parameters | `domain`, `contracts` |
| `adapters/` | Driven adapters, how tau calls out: one folder per port and one driver file each, `adapters/<port>/<driver>.py`. A driver translates between its technology and contract types, and decides nothing | `contracts`, and only the libraries it owns |
| `composition/` | The composition root: one provider per port, and the generated bound actions | `app`, `adapters`, `domain`, `contracts` |
| `entrypoints/` | Driving adapters, how the outside calls in: CLI, harness hooks, control socket, HTTP, MCP. Parse, call, render, map errors to exit codes | `composition`, `contracts` |

What changes from ADR-0003:

- `app/` no longer imports `adapters/`, and adapters no longer import `domain/`. A shape both need is a contract type, generated from its CUE schema (TEP-0001 C1, C2).
- `composition` is new: the composition root, where the whole object graph is wired. It reads config and channel, picks one driver per port, loads config, flags and telemetry sinks into the **Context**, and binds each action's port parameters. An entrypoint gets its bound actions from it: `composition/actions.py` is generated from `app/`, one typed sync function per action with its port parameters dropped, and a test fails when it is stale. Python's types can't drop a keyword parameter from a signature, so a generic binder would leave every entrypoint call untyped.
- Adapters never import each other. A driver that needs another port (the config driver needs the env port) receives it from the composition root. That rule replaces today's two env fences and the Rex fence.
- The control socket moves to `entrypoints/`.

**Two ways in, by kind.** A *capability* (bus, terminal, git, browser) is a port parameter, so an action's signature says what it touches and a test passes a fake. An *ambient* service (config, flags, telemetry) is read from the Context, as the glossary's **Context** already says, so it doesn't widen every signature. The composition root fills both. The CLI derivation drops port parameters, because they aren't user input.

## Layout, derived

| Thing | Path | Name |
| :--- | :--- | :--- |
| Port | `contracts/<port>.py` | `class <Port>(Protocol)` |
| Port payloads | `schemas/<port>.cue` → `contracts/generated/<port>.py` | the CUE definitions' names |
| Driver | `adapters/<port>/<driver>.py` | `class <Driver><Port>` (`RexTerminal`, `NatsBus`) |
| Fake | `tau/testing/fakes/<port>.py` | `class Fake<Port>` |
| Conformance suite | `tau/testing/conformance/<port>.py` | runs against every driver and the fake (TEP-0001 G6, OV2) |
| Action | TEP-0003 C4 | `<ns>.<resource>.<verb>` |
| Domain module | `domain/<ns>.py`, or `domain/<ns>/<resource>.py` once it grows | the namespace it serves |
| Program | `entrypoints/<program>.py`, `[project.scripts]` | the binary's name |
| Tests | `tests/models/`, `tests/specs/`, `tests/unit/<layer>/` | `test_<module>.py`; TEP-0001 decides each one's tier |

`tau/testing/` is the `testing` extra on TEP-0002's export surface. It sits outside the six layers, may import `contracts` and the test tools, and is never imported by `tau` itself.

## Ports and drivers now

The current adapters, mapped onto ports. Each port and driver name is a TEP-0003 term. A port is named for its role, singular. Where its noun would collide with a resource's (`docs`, `telemetry`) or a TEP's own term (`registry`), it takes a role noun, and the model records the former name in `formerly`. Rollout step 3 settles them with their conformance suites.

| Today | Port / driver | Owns |
| :--- | :--- | :--- |
| `bus_nats` | `bus/nats` | `nats` |
| `terminal_rex` | `terminal/rex` | — (the `rex` binary, through `subprocess`, shared below) |
| `cdp` | `browser/cdp` (uses the `process` port, to launch Chrome) | `httpx`, `websockets` |
| `chatgpt_cdp`, `chatgpt_parse` | `chatgpt/web` (uses the `browser` port) | — |
| `chatgpt_bundle` | `archive/fs` (formerly `bundle`) | — |
| `env` | `env/os` | `os` |
| `config` | `config/file` (uses the `env` port) | — |
| `docs_fs` | `doc_store/fs` (formerly `docs`) | — |
| `gh_pr`, `gh_telemetry` | `forge/gh` | — |
| `git_release` | `git/cli` | — |
| `mail_fs` | `mail_store/fs` | — |
| `mail_claude`, `mail_antigravity` | `harness/claude`, `harness/antigravity` | — |
| `release_build` | `build/uv` | — |
| `templates` | `template/package` (formerly `templates`) | `importlib` |
| `vocabulary` | `schema_engine/cue` (formerly `registry`; runs `cue export`) | — |
| `telemetry` | `recorder/jsonl` (formerly `telemetry`; ambient, through the Context) | — |
| `control_socket` | moves to `entrypoints/control_socket.py` | `asyncio` streams |

A driver owns only a library that does IO. A parser such as `json` or `tomllib` has no owner: `build/uv` reads `pyproject.toml` with `tomllib` as `config/file` reads config. An owned library is a top-level module, because the import graph sees no deeper.

`subprocess` is used by several drivers, each running a different binary. It is owned by one small driver of a `process` port, which the others receive from the composition root. So "each library has exactly one owner" holds without an exception.

## The architecture registry

`schemas/architecture.cue` is the model. In TEP-0002's terms, `layers` is a constraint, and `ports` and `programs` are registries.

```cue
#Layer: "contracts" | "domain" | "app" | "adapters" | "composition" | "entrypoints"

layers: close({[#Layer]: {
	rank: int
	may_import: [...#Layer]
	_lower: [for t in may_import {layers[t].rank < rank}]
	_lower: [...true] // AI1: imports point strictly down, so no cycle
}}) // AI5: closed, so no overlay adds a layer
layers: {
	contracts: {rank: 0, may_import: []}
	domain: {rank: 1, may_import: ["contracts"]}
	app: {rank: 2, may_import: ["domain", "contracts"]}
	adapters: {rank: 2, may_import: ["contracts"]}
	composition: {rank: 3, may_import: ["app", "adapters", "domain", "contracts"]}
	entrypoints: {rank: 4, may_import: ["composition", "contracts"]}
}

// The layout table below, as data: the checks derive every folder name from it, so moving a
// folder is one edit here. Fixed, like the layers.
paths: {
	port:    "contracts/{port}.py"
	driver:  "adapters/{port}/{driver}.py"
	fake:    "testing/fakes/{port}.py"
	suite:   "testing/conformance/{port}.py"
	actions: "app"
}

ports: [#Identifier]: {
	ambient: *false | true // reached through the Context, not a parameter
	drivers: [#Identifier]: {
		owns: [...string]                   // libraries only this driver may import
		uses: [...or([for p, _ in ports {p}])] // AI4: other ports the composition root hands it
	}
	default: or([for dn, _ in drivers {dn}]) // AI2: one driver, and a registered one
}

_owners: {for p, port in ports for dn, d in port.drivers for lib in d.owns {(lib): "\(p)/\(dn)": true}}
_single: {for lib, o in _owners {(lib): len(o) & 1}} // AI3

programs: [#Identifier]: {entrypoint: string, kind: "script" | "tool" | "service"}
```

tau's entries set each port's default as a CUE default, `default: *"nats" | _`, so an overlay replaces tau's driver by registering its own and naming it, which TEP-0002 calls a default override. This was run with CUE v0.18.0 (`cue vet -c`), with `env/os`, `config/file` and `bus/nats` as entries. The base vets. An overlay adding a port vets, and so does one that adds a `bus` driver and makes it the default. Each seeded bug below is refused, AI1 and AI3 also as standalone fixtures, so the invariant refuses them and not only a list conflict with the base. `schemas:export` writes the registry to `schemas/generated/architecture.json` for the tools.

## The check

One import-linter contract type, `tau_architecture`, reads `architecture.json` and builds every contract from it:

- for each layer, one `forbidden` contract to every layer outside its `may_import`, with indirect imports allowed, because a layer reaches the rest through the layers it may import (`entrypoints` reaches `app` through `composition`). A `layers` contract can't express this, because it lets a layer import everything below it: `entrypoints` could import `app`, `adapters` and `domain`;
- for each owned library, a `forbidden` contract from all of `tau` except its owner;
- an `independence` contract over `adapters/<port>/` packages, and another over `programs`.

`py/pyproject.toml` then holds one contract entry in place of nine. The type is exported in a `lint` extra, so an overlay instantiates it for its own root package with its own registry entries (TEP-0002's lint configuration extension point).

Architecture tests in `py/tests/test_architecture.py` cover what imports can't:

- every port in the registry has a Protocol, a fake, a conformance suite and at least one driver at the paths `paths` derives;
- every module under `adapters/` is a registered driver;
- every action's port parameters are keyword-only and typed by a registered port;
- every module is in a layer. Package data such as `tau/templates/` belongs to the driver that reads it (`template/package`).

The named `check` is `mise run boundaries`. With the `tau_architecture` contract in place it fails with 38 imports: the 29 measured above, plus 9 from `entrypoints` into `app` that go through `composition` once it exists. It passes when rollout step 3 lands.

## Model obligations (before building)

The registry is small and closed, so CUE checks AI1 to AI3 and AI5 at T1, with a refusal fixture seeding each bug (TEP-0001 C3). AI4's cycle half is a Python architecture test, because CUE can't follow a path of any length.

| Id | Invariant | Seeded bug the fixture must catch |
| :--- | :--- | :--- |
| **AI1** | `may_import` is acyclic, and `contracts` imports nothing | `contracts: may_import: ["domain"]` |
| **AI2** | Each port's default is one of its registered drivers | `bus: default: "grpc"` with no `grpc` driver |
| **AI3** | Each library has exactly one owner | `os` listed under `env/os` and `config/file` |
| **AI4** | A driver's `uses` names registered ports (CUE) and makes no cycle (test) | `bus/nats` uses `nope`; `config/file` uses `config` |
| **AI5** | No overlay changes `layers`: a new layer, or a different `may_import`, narrower or wider, is refused | An overlay adds a seventh layer; one adds `app` to `adapters.may_import`; one drops `domain` from `app.may_import` |

## Revisiting the model

The model changes when the code needs it to, and the change is in the open:

- A PR that needs a new port, driver, library or program adds its registry entry in the same PR. The checks then hold it to the model.
- A PR that needs a different layer table amends this TEP first. A layer change moves every module's fence, so it gets its own decision.
- Every reconcile pass (TEP-0000) compares the registry with the tree. A registered port with no driver, or a driver nobody binds, is deleted, or the TEP explains why it stays.

## Rollout

On the stack above TEP-0003's rename layer:

1. This TEP.
2. `schemas/architecture.cue`, its export, the `tau_architecture` contract type, its refusal fixtures and the layout checks. They report without gating: `mise run architecture:check -- --report` counts the contract's breaks and the layout problems, and CI prints both counts on every pull request against its base, with a warning when either rises. The base is measured by its own checker and registry, so a change that renames a folder or the tools is compared with the rules the base had, not judged by the new ones. The nine contracts in `pyproject.toml` stay the gate meanwhile. Once both counts reach zero, CI drops `--report` and `architecture:check` gates, failing on any count. Red: 38 imports, plus every driver path.
3. The `tau/composition/` package. Actions take ports as keyword-only parameters, and the CLI derivation drops them. Adapters move to `adapters/<port>/<driver>.py`, and their domain logic moves to `domain/`. The control socket moves to `entrypoints/`. Fakes and conformance suites go in `tau/testing/`. Green. Split by namespace if the layer is too large to review; each split lowers the counts. The split that brings both to zero makes the checks required: the contract replaces the nine in `pyproject.toml`, the layout checks join `mise run check`, and the burn-down report is deleted.
4. ADR-0003's section 1 is superseded by an ADR recording this model, per TEP-0000, because a layer change is expensive to reverse.

## Minimalism test

- **Value.** It removes observed failures: 38 imports across the intended boundaries, three one-off fences, an inbound surface in the outbound layer, and test-only parameters that leak into action names (Motivation).
- **No added steps.** Nine hand-written contracts become one entry. A new adapter needs one registry entry, which replaces a hand-written contract. Writing a test no longer needs a second, port-taking copy of an action.
- **Removable.** If a year of gate runs shows that an architecture test never failed, delete it. If an overlay never instantiates the contract type, drop it from the `lint` extra, and keep it as tau's own contract.

## Decisions

- **D1** The composition root is a package, `tau.composition`, named for the pattern: Seemann's *composition root*, the one place an application's object graph is composed. It holds one provider function per port, and generated bound actions. Cosmic Python calls the same module `bootstrap.py`; that name was rejected because *bootstrap* also names a minimal-dependency zone for build-critical commands, a different idea kept free for its own TEP. A DI container was rejected: it would be a framework where one function will do. A generic `bind(action)` was rejected: it returns `Callable[..., T]`, so no entrypoint call would be type-checked.
- **D2** Capabilities come in as keyword-only parameters, and ambient services through the Context. All-through-Context was rejected because it hides what an action touches. All-as-parameters was rejected because config would then sit in every signature.
- **D3** Adapters may import only `contracts`. Allowing `domain` was rejected: then a driver can decide things, and a conformance suite can't see what it decided.
- **D4** The model is CUE data read by a custom import-linter contract type. A generated `importlinter` file was rejected, because it is a second copy that could drift.
- **D5** Outer layer names. The outer layers keep the folder names `entrypoints/` and `adapters/`, and the hexagon's terms live in their definitions: `entrypoints/` holds the driving adapters, how the outside calls in, and `adapters/` the driven adapters, how tau calls out. The criterion is what is clearest and most obvious to a reader, agent or person: someone opening the tree cold should guess each folder's contents and which way its imports point. They are also Cosmic Python's names. Rejected:
  - `driving/` and `driven/`: they need hexagonal vocabulary to read, and they are adjectives where a folder wants a noun. This was built in #285, which was closed unmerged; its branch is kept as a backup ref.
  - `inbound/` and `outbound/`: they give a direction but not what the folder holds.
  - `cli/` and `integrations/`: the first stops being true at a second entry point, such as the control socket or a harness hook.

## References

- Alistair Cockburn, [Hexagonal Architecture](https://alistair.cockburn.us/hexagonal-architecture/) (ports and adapters).
- Harry Percival and Bob Gregory, [*Architecture Patterns with Python*](https://www.cosmicpython.com/book/chapter_13_dependency_injection.html), ch. 13: dependency injection and `bootstrap.py`.
- Mark Seemann, [*Composition Root*](https://blog.ploeh.dk/2011/07/28/CompositionRoot/) (2011): where an application's object graph is composed, as close to its entry point as possible.
- import-linter: [contract types](https://import-linter.readthedocs.io/en/stable/contract_types/) (layers with independent siblings, forbidden, independence), [custom contract types](https://import-linter.readthedocs.io/en/stable/custom_contract_types/).
- CUE: [the logic of CUE](https://cuelang.org/docs/concept/the-logic-of-cue/).
