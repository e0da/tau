---
id: tep-0010
kind: tep
status: draft
title: The Grammar
applies_to: repo
depends_on:
  - tep-0000
  - tep-0002
  - tep-0003
  - tep-0004
occurrences:
  - date: 2026-12-10
    ref: "#321"
    note: "Overlays used their own layouts, scripts/ directories and console scripts, and none of tau's checks judged them."
makes_stale:
  - tep-0002
  - tep-0004
glossary:
  - term: Grammar
    definition: "The one closed set of layouts, names, layers, test kinds, languages and constructs every repo in a chain is held to. What it doesn't admit fails the check; making room is a deliberate change in tau that then holds everywhere."
  - term: Root
    definition: "A top-level entry of a repo, admitted by the roots registry. A root holds data or configuration, never code that runs. An overlay adds one with a reason."
  - term: Language entry
    definition: "A grammar registry entry mapping one language's workspace onto the layers and test kinds. A source file whose extension belongs to no language entry, or that sits outside its language's workspace, fails the check."
---

# TEP-0010: The Grammar

## Summary

tau defines one **grammar**: a restricted set of layouts, names, layers, test kinds and allowed constructs. It applies to every repo in a chain and every language in it (Python, Elixir, CUE). The grammar is **closed by default**: whatever it doesn't admit fails the check. To make room for something that doesn't fit, you change the grammar on purpose, by a TEP or an amendment, and the change then holds everywhere. A lesson settled once becomes a rule and a check in the grammar, not prose in one repo. From any file, the grammar says where a thing goes, what it is called, and how to extend the system.

## Its parts

The grammar is the union of registries that already exist or are proposed. This TEP binds them into one grammar and one check, and makes each one closed:

| Part | Owner | Registry |
| --- | --- | --- |
| Names | TEP-0003 | vocabulary terms, retired words |
| Layers and imports | TEP-0004 | `#Layer`, `may_import` |
| Layout | TEP-0004 | `paths`, and the new `roots` |
| Ports, drivers, programs | TEP-0004 | `ports`, `programs` |
| Test kinds | TEP-0007 (#288) | `tests/{models,specs,unit/<layer>}`, conformance under `testing/` |
| Languages | this TEP | `languages`: each one maps the layers and test kinds onto its own workspace tree, names its file extensions, and names the enforcer configuration that bounds it (D6) |
| Guidance | #302 | rules, skills, budgets |

**Languages.** A language enters the grammar as a registry entry that says how its workspace roots map to the six layers and the test kinds. Python maps to `py/<package>/<layer>/`. An Elixir workspace maps its layers in its own tree (TEP-0009's (#318) `ex/`). CUE is data, so it lives under `schemas/` and has no layers. A source file whose extension belongs to no language entry, or that sits outside its language's workspace, fails the check.

**Extending the grammar.** An overlay contributes entries to the open registries (terms, ports, roots, actions, guidance) under its namespace, through its registration. It can't add a layer, a test kind or a language. Those are grammar changes, made in tau, and so they apply to every repo.


## Consequence: overlays share the layout

An overlay is laid out the same way tau is, and the same check judges it. When you open any repo in a chain, everything goes in the same place.

### One layout in every repo

- **Code.** Each workspace holds the six layers under its own root package: `py/<package>/{contracts,domain,app,adapters,composition,entrypoints}/` and `testing/{fakes,conformance}/`, with the same names and the same import rules. A workspace in another language (TEP-0009's (#318) `ex/`) keeps the same layers in its own language's tree. The layers belong to each workspace, not only to Python.
- **Tests.** Each workspace has its own tests, beside its package: `py/tests/{models,specs,unit/<layer>}/` (TEP-0007 (#288)). There is no top-level `tests/`.
- **Roots.** Every top-level entry is one the model knows. The `roots` registry has two kinds of entry:
  - **Workspace roots**: one for each language entry (`py`, and later `ex`).
  - **Data roots**: `schemas`, `docs`, and the harness guidance (`harness/` today; #302 replaces it with `skills/`, `guidance/` and a generated plugin directory), along with the tool files and directories (`mise.toml`, `lefthook.yml`, `.github/`, `.githooks/`, `.claude/`, `AGENTS.md`, `CLAUDE.md`, `README.md`, `GLOSSARY.md`, `LICENSE`, the dotfiles).

  Each data root lists the file globs it may hold. The check refuses any other file there, and any file with an executable bit or a shebang. An overlay adds a data root as a registry entry with a reason and its globs. For example, an inventory tree lists its YAML and its templates, and a template is data until a driver renders it.
- **Tool files only call `tau`.** Each command in a `mise` task, a git hook or a CI workflow step runs `tau …`, `mise run …`, or a tool the root's entry names (`uv`, `cue`, `gitleaks`, `actionlint`). It never runs a repo file directly, and it never holds inline logic past one command.
- **No `scripts/`, no `src/`, and no console scripts in an overlay.** Code that runs is an action in `app/`, reached through an entrypoint. A command is a registered action, which tau's CLI derives as `tau <namespace> <resource> <verb>` (TEP-0002, Actions). A separate binary or a service is a registered **program** (kind `tool` or `service`). This TEP amends TEP-0004 REQ-6: only tau registers programs, with its entrypoint in `entrypoints/`. tau's own `chatgpt-export` is one. Only tau declares programs: each console script in tau's `[project.scripts]` names one of them, and an overlay declares no console scripts at all. An overlay's long-running work is an action as well (`tau <namespace> <resource> serve`).

### Plug-in points

There is no new plug-in point. An overlay plugs in only through its TEP-0002 registration, and the registration gains the registries this TEP and TEP-0003 own:

| Registry | An overlay adds |
| --- | --- |
| `ports` (architecture) | ports and the drivers that implement them, under its namespace; `programs` stays tau's own |
| `roots` (architecture) | data roots, each with a reason and its file globs |
| terms (vocabulary) | its own terms and retired words |
| actions, drivers, topics, config (TEP-0002) | unchanged |
| guidance (rules, skills; #302) | rules and skills, merged across the chain |

### tau resolves the graph

- `tau` is the one command line every overlay plugs into. Running `tau` reads every `tau.overlay` entry point in its environment and orders the registrations by each distribution's pin: the chain is the dependency order, as in TEP-0002.
- The graph must be a single line. If two overlays pin the same repo and neither pins the other, tau refuses with exit 4 and names both.
- tau's composition root merges the registrations and wires the drivers. An overlay never imports another repo's composition or entrypoints, and never starts tau. It imports only the export surface beneath it: `contracts`, `domain` and `testing`.
- tau names no overlay. Adding or removing an overlay never changes tau's code or its own registries (OI4). An overlay's declared overrides change only the merged result.

### One check, every repo

- `tau architecture check` runs in each repo against the merged model: tau's `architecture.cue` and `vocabulary.cue`, unified with each overlay's contributions down the chain.
- It runs the same rules everywhere, through the reusable CI (#212):
  - imports per layer;
  - layout from `paths`;
  - top-level entries against `roots`, which refuses `scripts/` and `src/`;
  - each data root's files against its globs, with no executable bits and no shebangs;
  - source files against the language entries;
  - tool-file commands (`mise` tasks, git hooks, CI steps) against the allowed commands;
  - each console script against one of tau's registered programs; an overlay that declares any console script fails;
  - names against the vocabulary;
  - guidance budgets, once #302 lands.
- The checker ships in the `tau` package, not in `tau_dev`, so an overlay gets it by pinning tau. `--report` prints the counts, and a run without `--report` fails on any count above zero.
- An overlay adopts it as a burn-down (TEP-0007 (#288)): report-only until both counts reach zero, then gating.

## Prior art and what we reuse

None of the patterns below is new. What this TEP adds is how it combines them, and the four places it departs from them.

| Pattern | What we reuse |
| --- | --- |
| Architecture fitness functions (Ford, Parsons, Kua) | Every rule of the grammar is an automated check that runs on every change, not a review habit. |
| Convention over configuration, the paved road | One layout answers "where does this go", so no repo has to configure it. |
| Microkernel or plugin architecture; NixOS modules and overlays are the closest fit | A small core that plug-ins extend through declared points, merged in a defined order. |
| Ubiquitous language (DDD), with ports and adapters | Names come from one vocabulary, and the hexagon's layers are fixed (TEP-0003, TEP-0004). |
| The task-runner pattern (`cargo xtask`, Mix tasks) | Commands are code in the project's own language, run through one runner. Here that runner is `tau`, and there is no `scripts/`. |
| The KEP and PEP process | The grammar changes only through a TEP (TEP-0000). |

Where we depart, and why:

- **One grammar above the languages.** Fitness functions and task runners are set up per language. Here one model generates every language's rules, so a lesson settled once holds in each language.
- **Closed by default.** A paved road can be left. Here leaving it fails the check, so anything off the road has to be added to the grammar on purpose.
- **The base resolves the graph.** In NixOS, a configuration chooses and evaluates its own modules and overlays. Here tau discovers what is installed and orders it, so no overlay wraps or instantiates another (TEP-0002, REQ-1).
- **No forks in the graph.** NixOS allows any set of modules and overlays and settles conflicts by priority. Here the chain is a line, a deliberate simplification: each slot has one ordered answer, so there's no priority system to learn.

## Decisions

- **D1** Home: a new TEP, because the grammar spans TEP-0003, TEP-0004 and TEP-0007 (#288), and the overlay layout is only one consequence of it. Rejected: amending TEP-0004 alone, which would leave names and test kinds outside the one check. TEP-0002 keeps pin, register and sync, and gains one line pointing here.
- **D2** This amends TEP-0004 REQ-6, which let overlays add programs. Commands come only through `tau`, as registered actions, and an overlay declares no console scripts. tau's own separate binaries (programs, such as `chatgpt-export`) are the only console scripts in the chain. Rejected: letting an overlay register a program with a console script, because each one would be a second entrypoint beside `tau`.
- **D3** Roots are a closed registry. Each data root lists its file globs, and the check refuses executable files in it. Rejected: a fixed list, which would force tau to know overlay data trees (ADR-0001 rule 1); an open list, which lets `scripts/` back in; and a rule that a root "holds no code" with no globs, which no check could enforce.
- **D4** The checker moves from `tau_dev` into `tau`. Rejected: overlays installing tau's dev package, which isn't part of the export surface.
- **D5** Closed by default: each grammar registry an overlay can't extend (layers, test kinds, languages) is a constraint. The rest are registries with an entry schema. Nothing is open-ended.
- **D6** `tau architecture check` builds no general engine. Where an existing enforcer judges a rule, the check uses it: imports go through TEP-0004's custom import-linter contract type, which reads the model directly so no config file is generated (TEP-0004 D4); Elixir uses boundary and Credo; schemas use `cue vet`. The rest are small checks in `tau`, each one a pure function over the model and the file tree: layout from `paths`, `roots` and their globs, language extensions, tool-file commands, console scripts, names, and guidance budgets. Every result comes back in one report format. Rejected: one custom engine that re-implements the import and lint enforcers.
- **D7** Overlays are discovered through standard Python entry points (the `tau.overlay` group) and ordered with a plain topological sort. pluggy comes in only if hooks are ever needed (TEP-0002 has none). Rejected: a custom discovery mechanism.
- **D8** Lanes, roles and skills use standard portable formats: `AGENTS.md`, the open Agent Skills format, and CUE data. The source names no harness, and each harness gets a generated adapter: a Claude Code plugin, Codex and Antigravity. The three harnesses share `AGENTS.md` and Agent Skills, but differ in how they include files, how they scope rules to paths, and their context budgets. So the source keeps an `AGENTS.md` core with no imports, and each adapter does what its harness needs. Claude Code's keeps `@path` imports and `paths:` rules. Antigravity's rewrites imports into its own include syntax and turns a path rule into a model-decided rule. Codex has no includes, so its adapter inlines imported files and turns a path rule into a nested `AGENTS.md`. This is coordinated with #302's multi-harness spike. Rejected: writing guidance in one harness's own format.
- **D9** A registered action is a plain CLI subcommand, registered through an entry point. There is no custom command framework.
- **D10** Where a standard name exists, the vocabulary uses it: event router, event processing, and CloudEvents attribute names as that spec spells them. A name is invented only for something that is truly ours (TEP-0003).

## Open question

- TEPs and ADRs both exist. The proposal is to keep both and add a one-sentence boundary between them: a TEP proposes and collects evidence, and an ADR records a decision that is costly to reverse (TEP-0000). Merge them only if the overlap turns out to be large. Left open.

## Minimalism test

- **Value.** It removes what #321 found: overlays with their own layouts, `scripts/` directories and console scripts that no check judged. A lesson settled in one repo then holds in every repo.
- **No added steps.** The check runs inside each repo's existing gate, through the reusable CI.
- **Removable.** If a year of gate runs across every repo shows that a rule never fails where the underlying enforcer didn't also fail, drop that rule and keep the enforcer.

## Rollout

One `gh stack` in tau, landing before the naming layer:

1. This TEP.
2. The checker moves into `tau`, as `tau architecture check [--report]`, with the `roots` registry and the console-script rule.
3. Registry contributions read from registrations.
4. Graph resolution and the single-line refusal, with model obligation OI6: a fork is refused in every order.
5. The reusable CI runs it.

Each overlay then migrates in its own repo.
