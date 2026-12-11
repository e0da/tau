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
    ref: "#335"
    note: "Planning-record ids collided between open PRs in one overlay and were renumbered by hand several times."
  - date: 2026-12-10
    ref: "#321"
    note: "Overlays used their own layouts, scripts/ directories and console scripts, and none of tau's checks judged them."
makes_stale:
  - tep-0002
  - tep-0004
glossary:
  - term: Grammar
    definition: "The set of layouts, names, layers, test kinds, languages and roots a repo's code is held to: tau's, merged with each overlay's extensions and overrides down the chain. Code that doesn't fit the merged grammar fails the check. An item marked locked can't be overridden."
  - term: Root
    definition: "A top-level entry of a repo, admitted by the roots registry. A root holds data or configuration, never code that runs. An overlay adds one with a reason."
  - term: Language entry
    definition: "A grammar registry entry mapping one language's workspace onto the layers and test kinds. A source file whose extension belongs to no language entry, or that sits outside its language's workspace, fails the check."
---

# TEP-0010: The Grammar

## Summary

tau defines a **grammar**: layouts, names, layers, test kinds, languages and roots. It applies to every repo in a chain and every language in it (Python, Elixir, CUE). The grammar is **extensible**. An overlay defines its own terms, and extends or overrides any part of the grammar in its own namespace, so tau never carries an overlay's words. The check exists for assurance, not control: it proves the merged grammar is well defined, and that each repo's code conforms to the grammar in force there. Code the merged grammar doesn't describe fails, so making room for it means extending the grammar on purpose, where the extension can be seen and checked. The one restriction is a **lock**: tau, or an overlay beneath, can mark an item as not overridable. From any file, the grammar says where a thing goes, what it is called, and how to extend the system.

## Its parts

The grammar is the union of registries that already exist or are proposed. This TEP binds them into one grammar and one check, and makes every part of it extensible:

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

**Extending the grammar.** An overlay contributes to any part of the grammar through its registration, in its own namespace: terms, layers, test kinds, languages, roots, ports, programs, actions and guidance.
- **Extensions** add entries. Code in that overlay, and in overlays above it, is then judged against them.
- **Overrides** replace an item from beneath, by naming it with a reason (TEP-0002's declared override).
- **Locks** are the one restriction. tau or an overlay may mark an item as locked, and an override of a locked item is refused with exit 4, naming both sources. tau locks only what TEP-0002 already marks as constraints, plus one rule from #321: a root holds no code that runs, so there is no `scripts/`.

An extension holds only from the overlay that makes it upward. tau's own grammar and checks never change because an overlay exists (OI4).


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
- **No `scripts/`, no `src/`, and no unregistered console scripts.** Code that runs is an action in `app/`, reached through an entrypoint. A command is either a registered action, which tau's CLI derives as `tau <namespace> <resource> <verb>` (TEP-0002, Actions), or a registered **program** (TEP-0004 REQ-6, kind `script`, `tool` or `service`) with its entrypoint in `entrypoints/`. `programs` is an open registry: tau registers its own (`chatgpt-export`), and an overlay registers its own under its namespace. The same rules apply to both. Every console script in `[project.scripts]` must name a registered program.

### Plug-in points

There is no new plug-in point. An overlay plugs in only through its TEP-0002 registration, and the registration gains the registries this TEP and TEP-0003 own:

| Registry | An overlay adds |
| --- | --- |
| `ports`, `programs` (architecture) | ports and the drivers that implement them, and its own programs and their commands, under its namespace |
| `roots` (architecture) | data roots, each with a reason and its file globs |
| terms (vocabulary) | its own terms and retired words |
| layers, test kinds, languages (grammar) | its own entries, or overrides of unlocked ones, with a reason |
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
  - each console script against a registered program, in tau or in an overlay;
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
| The KEP and PEP process | tau's own grammar changes only through a TEP (TEP-0000). An overlay changes its grammar through its own registration. |

Where we depart, and why:

- **One grammar above the languages.** Fitness functions and task runners are set up per language. Here one model generates every language's rules, so a lesson settled once holds in each language.
- **The check gives assurance, not permission.** A paved road can be left, and nobody can see where. Here a repo may extend or override the grammar, but it does so through its registration, so every departure is named, checked to be well defined, and visible in the merged grammar.
- **The base resolves the graph.** In NixOS, a configuration chooses and evaluates its own modules and overlays. Here tau discovers what is installed and orders it, so no overlay wraps or instantiates another (TEP-0002, REQ-1).
- **No forks in the graph.** NixOS allows any set of modules and overlays and settles conflicts by priority. Here the chain is a line, a deliberate simplification: each slot has one ordered answer, so there's no priority system to learn.

## Scoped record ids

Every record a repo keeps (TEPs, ADRs, and any record kind an overlay registers, such as planning records) has an id scoped to the namespace of the repo that owns it. Each repo keeps its own records in its own tree. No repo ever files a record in another, so an overlay's records never leak into tau, and ids never collide across the chain.

### Form

- **Inside its own repo, an id is bare**: `tep-0010`, `adr-0003`, `<kind>-<n>`. A bare id always means the citing repo's own record (TEP-0002 D4).
- **Across repos, an id is qualified** by the owner's namespace: `tau:tep-0010`, `<overlay>:adr-0001`. In prose, name the repo when it isn't obvious: "tau's TEP-0010".
- **Grammar:** `[<namespace>:]<kind>-<n>[#<anchor>]`. The namespace is the repo's distribution name, which TEP-0002 already makes unique. `<kind>` must be a registered record kind.
- **Record kinds are a grammar registry.** tau registers `tep` and `adr`, and an overlay registers its own kinds in its namespace, as with every other part of the grammar.

### Where records live

- Each repo keeps its records under its own `docs/` (`docs/teps/`, `docs/adrs/`, and one folder for each kind it registers). An overlay's TEPs live in the overlay.
- A TEP that changes tau's grammar is filed in tau. A TEP that changes only an overlay's own extensions is filed in that overlay.

### References

- A qualified id points down the chain, never up or sideways (TEP-0002 D4). A repo beneath can't know the repos above it.
- `docs:check` resolves each qualified id against the owning repo's synced docs index at the pinned commit. An id that names a repo above or beside, or a record missing at the pin, fails.

### Numbering inside one repo

Two open branches that each take the next number collide when both merge. So **a record's number is the number of the pull request that adds it**, as Rust RFCs are numbered. A PR number is unique in its repo from the moment the PR is opened, anyone can read it, and nothing changes at merge. The sequence has gaps; ids filed before this amendment keep their numbers.

| Case | Form | Example |
| --- | --- | --- |
| One record of a kind in a PR | `<kind>-<pr>` | `tep-0342` |
| Several records of one kind in a PR | `<kind>-<pr>.<k>`, with `k` counting from 1 in the order the PR adds them | `r-0342.1`, `r-0342.2` |
| Written before any PR exists, such as in a local session | `<kind>-new-<slug>` | `r-new-fix-collisions` |

A provisional id is replaced, and every reference to it rewritten, in one edit on the branch once its PR exists, before review. It is never replaced at merge. `docs:check` refuses a provisional id on the default branch, and refuses two records with one id.

### The check

`tau architecture check` adds four rules to the "names" family:
- a record file's id is bare and uses a kind in the merged grammar's record-kind registry, registered by its repo or any repo beneath it;
- every qualified reference resolves as described under References;
- no two records in a repo share an id;
- no provisional id remains on the default branch.

## Decisions

- **D1** Home: a new TEP, because the grammar spans TEP-0003, TEP-0004 and TEP-0007 (#288), and the overlay layout is only one consequence of it. Rejected: amending TEP-0004 alone, which would leave names and test kinds outside the one check. TEP-0002 keeps pin, register and sync, and gains one line pointing here.
- **D2** Commands are registered: an action under `tau`, or a program in the open `programs` registry (TEP-0004 REQ-6), which an overlay extends under its own namespace just as tau does. The check governs every command; it bans none. Rejected: banning overlay console scripts, since overlays have real uses for commands of their own; and unregistered console scripts, since each would be an entrypoint outside the model.
- **D3** Roots are a registry. Each root lists its file globs, and an overlay adds its own roots or overrides one with a reason. The lock that a root holds no code that runs is tau's. Rejected: a fixed list, which would force tau to know overlay data trees (ADR-0001 rule 1); and an unregistered tree, which no check could judge.
- **D4** The checker moves from `tau_dev` into `tau`. Rejected: overlays installing tau's dev package, which isn't part of the export surface.
- **D5** The grammar is extensible, and the only restriction is a lock. Every part of it is an extensible registry with an entry schema, and an overlay extends or overrides it in its own namespace. Locks reuse TEP-0002's constraints. Rejected: a grammar closed to overlays, where only tau could add a layer, a test kind or a language. That would push an overlay's words and needs into tau, and would control overlays rather than give assurance.
- **D6** `tau architecture check` builds no general engine. Where an existing enforcer judges a rule, the check uses it: imports go through TEP-0004's custom import-linter contract type, which reads the model directly so no config file is generated (TEP-0004 D4); Elixir uses boundary and Credo; schemas use `cue vet`. The rest are small checks in `tau`, each one a pure function over the model and the file tree: layout from `paths`, `roots` and their globs, language extensions, tool-file commands, console scripts, names, and guidance budgets. Every result comes back in one report format. Rejected: one custom engine that re-implements the import and lint enforcers.
- **D7** Overlays are discovered through standard Python entry points (the `tau.overlay` group) and ordered with a plain topological sort. pluggy comes in only if hooks are ever needed (TEP-0002 has none). Rejected: a custom discovery mechanism.
- **D8** Lanes, roles and skills use standard portable formats: `AGENTS.md`, the open Agent Skills format, and CUE data. The source names no harness, and each harness gets a generated adapter: a Claude Code plugin, Codex and Antigravity. The three harnesses share `AGENTS.md` and Agent Skills, but differ in how they include files, how they scope rules to paths, and their context budgets. So the source keeps an `AGENTS.md` core with no imports, and each adapter does what its harness needs. Claude Code's keeps `@path` imports and `paths:` rules. Antigravity's rewrites imports into its own include syntax and turns a path rule into a model-decided rule. Codex has no includes, so its adapter inlines imported files and turns a path rule into a nested `AGENTS.md`. This is coordinated with #302's multi-harness spike. Rejected: writing guidance in one harness's own format.
- **D9** A registered action is a plain CLI subcommand, registered through an entry point. There is no custom command framework.
- **D10** Where a standard name exists, the vocabulary uses it: event router, event processing, and CloudEvents attribute names as that spec spells them. A name is invented only for something that is truly ours (TEP-0003).
- **D11** Record ids are scoped by namespace: bare within the owning repo, qualified across repos. A record's number is the number of the PR that adds it. The first version of this decision allocated numbers at merge and was withdrawn: a review found it can't pass the merge gate, because a squash merge can't rewrite files, renumbering on the branch dismisses the approval while another PR can still merge, and renumbering after merge puts a provisional id on the protected branch.
  - Rejected: a repo prefix inside the number (`<repo>-tep-0001`), as TEP-0002 D4 already rejected; it breaks the `tep-NNNN` form and has to change if a repo is renamed.
  - Rejected: number ranges per repo, which the base would have to hand out, naming its overlays.
  - Rejected: random suffixes on every id (`tep-01jf…`), which a person can't read or say aloud.
  - Rejected: taking the next number on the branch and refusing duplicates on main. The second PR to merge must renumber by hand, which already failed several times (#335).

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
