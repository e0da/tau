---
id: tep-0002
kind: tep
status: draft
title: Overlays
applies_to: repo
depends_on:
  - tep-0000
  - adr-0001
  - standard-api-and-entrypoints
  - workflow-releases-and-deprecation
glossary:
  - term: Base
    definition: "The repo every overlay chain starts from: e0da/tau. It names no overlay."
  - term: Overlay
    definition: "A repo that pins the repo beneath it and contributes to its extension points. It may override a policy with a declared reason, guarantee a key for every overlay above it, and add registry entries; it never changes a guarantee declared beneath it. Never called a 'layer' (a hexagonal code layer)."
  - term: Overlay chain
    definition: "The base, then each overlay pinning the one beneath it. Its order is the dependency order. Never a 'stack' (a PR stack) or 'layers' (hexagonal code layers)."
  - term: Top overlay
    definition: "A machine's highest overlay. Its chain generates the machine's user-level files."
  - term: Extension point
    definition: "One place an overlay contributes: actions, drivers, schemas, lint configuration, gate stages, docs and rules, the agent harness, topics, and config and flags. A harness hook is a harness's own extension point."
  - term: Contribution
    definition: "What an overlay supplies at an extension point: a policy overridden with a reason, a key guaranteed, or a registry entry added."
  - term: Guarantee
    definition: "A value or rule that the base or an overlay fixes for every overlay above it. Any repo in the chain may declare one, tau included, and may promote a policy it inherited to a guarantee. No overlay above it may override it."
  - term: Policy
    definition: "A value or rule an overlay may move either way for its own repo, by declaring an override with a reason, which the sync records. Every rule and config value is a policy unless a repo in the chain has guaranteed it."
  - term: Registry
    definition: "An open map an overlay adds entries to, under a namespace it owns; it can't change an existing entry. #ChannelRegistry is one."
  - term: Override
    definition: "Replacing, in a more specific overlay, a policy from a repo beneath it, declared with the policy's id and a reason, which the sync records. An undeclared difference, or any override of a guarantee, is refused."
  - term: Registration
    definition: "The typed record an overlay's tau.overlay entry point returns: its namespaces, actions, drivers, topics and config. Not called a 'plugin', which means a Claude Code package."
  - term: Pin
    definition: "An overlay's dependency on the repo beneath it: a commit, recorded in its lockfile. A tag only names one. A pin bump moves it."
  - term: Export surface
    definition: "What a repo offers overlays: its listed modules, the files under export/, and its testing extra. A breaking change to it must be marked '!'."
  - term: Deny-list
    definition: "Terms an overlay forbids in the base, supplied as a config level that the base's leak check reads. Holds only where the overlay is installed."
  - term: Qualified id
    definition: "A doc id prefixed with the distribution name of the repo that owns it, <repo>:<doc-id>[#<anchor>], such as tau:tep-0001. Used only to cite a repo beneath; a bare id always means the citing repo's own doc."
  - term: Namespace
    definition: "A folder grouping two or more coupled resources, or resources whose nouns would collide (chatgpt.conversation, bus.inbox). One level only: app/<namespace>/<resource>.py. Never called a 'domain'. Claimed by exactly one repo in an overlay chain, for its actions, topics, CloudEvent types and config keys."
makes_stale:
  - tep-0001
  - adr-0001
  - tep-0000
  - workflow-git-and-github
  - workflow-pr-review
  - workflow-releases-and-deprecation
  - standard-api-and-entrypoints
  - standard-testing-and-ci
  - model-0001-software-channels
---

# TEP-0002: Overlays

> Terms updated by TEP-0003 (#209): config layer → config level, `max_layer_lines` → `max_pr_lines`, private overlay → overlay.

> Terms updated by TEP-0004: contract suite → conformance suite.

## Summary

tau is a **base**. An **overlay** is a repo that pins the repo beneath it and contributes to its **extension points**. The base, then each overlay pinning the one beneath it, is an **overlay chain**. tau never names an overlay, and no overlay changes what is beneath it.

Every contribution is one of three kinds. An overlay may **override a policy** (naming it, with a reason the sync records), **guarantee a key** for every overlay above it, or **add a registry entry** under a namespace it owns. Anything else is refused, naming both sources; an override of a guarantee is refused, naming the repo that declared it.

Three mechanisms carry every extension point:

1. **Pin.** The overlay depends on the repo beneath it with the native package manager. The lockfile records the commit. Everything the base exports to overlays ships inside its package, so one pin moves all of it.
2. **Register.** At run time, an overlay's entry point returns one **registration**: its namespaces, actions, drivers, topics and config. tau merges registrations in chain order.
3. **Sync.** At tool time, `tau overlay sync` writes the exported files from the pinned package into the overlay, and generates the top overlay's user-level files. `--check` reports drift.

The assurance rules at the overlay boundary (what an overlay may assume, and what it must test) are TEP-0001's OV1 to OV5.

## Motivation

1. **The charter promises overlays, but nothing defines how one plugs in.** ADR-0001 says an overlay "may extend tau's behavior and may override it", and that "How an overlay plugs in is not settled yet." There is no entry-point discovery in the package, the CLI's dispatch is hand-written and closed, and lint and import rules exist only in tau's own `pyproject.toml`.
2. **The installed package can't carry anything but code.** Pinning tau by commit works today (`uv add "tau @ git+https://github.com/e0da/tau@<sha>#subdirectory=py"`), but the installed wheel holds only `py/tau/`. The schemas, the docs index, `AGENTS.md`, `GLOSSARY.md` and the lint configuration are missing, so an overlay could only copy them, and copies drift.
3. **Copied harness files collide silently.** When several repos link files of the same name into a harness's user directory, the last one linked wins, and nothing reports the collision.
4. **Contradictory instructions reach agents.** When an overlay overrides a rule but agents still read the base's text, a session sees two answers. This was a review Blocker on ADR-0001's own amendment.

## Requirements

- **REQ-1** tau names no overlay, and an overlay can be added or removed without a change to tau (ADR-0001 rule 1).
- **REQ-2** An overlay may extend tau and may override it; override is first-class (ADR-0001 rule 2).
- **REQ-3** Overlays inherit tau's rules, schemas and configuration by extending them, never by copying them, so they converge by construction.
- **REQ-4** Every rule has a check, and an exemption carries a reason.
- **REQ-5** Dependencies are added with native commands, and lockfiles are committed (`AGENTS.md`).
- **REQ-6** No compatibility shims or transitional layouts (`AGENTS.md` "No half-measures").
- **REQ-7** Harness configuration is conformed by idempotent sync commands that can also be queried, never by tracking a generated file.
- **REQ-8** Chains are as deep as needed: every rule here holds for any number of overlays, not just one.

## Contribution kinds

| Kind | The repo beneath declares | An overlay may | It may never | Checked by |
| --- | --- | --- | --- | --- |
| **Guarantee** | A value or rule it fixes for every overlay above it | Declare its own guarantees, or promote a policy it inherited to one | Override a guarantee declared beneath it | The merge refuses, naming the repo that declared it |
| **Policy** | A value or rule, overridable by default | Move it either way for its own repo, naming it, with a reason the sync records | Override it silently | The merge refuses an undeclared or unreasoned override |
| **Registry** | An open map with an entry schema | Add entries under a namespace it owns | Change or delete existing entries | Unification fails on a changed entry; a namespace clash is refused |

The model comes from CUE, where all three are checkable today:

```cue
// A guarantee: a concrete value is final, so no overlay above can change it.
#Doc: kind: or([for k, _ in #Kinds {k}])
// Registry: an overlay adds keys; changing an existing key fails.
#Kinds: [string]: {governed: bool}
#Kinds: adr: {governed: true}
// A policy: an overlay above may replace it, with a declared reason.
#Policy: {stack_tool: *"gh-stack" | string, max_pr_lines: *300 | int}
```

Unification can't add a member to a closed disjunction. So wherever an overlay should be able to add something (a doc kind, a record type, a flag), the base must leave a registry, not an enum. tau's own `#DocFrontMatter: #TEP | #ADR | #OtherDoc` shows the shape: the disjunction stays closed, the shared `kind` enum becomes a registry, and an overlay gives its own kind a schema by narrowing `#OtherDoc` (`if kind == "<its-kind>" {…}`). Checked in CUE: an overlay's kind validates against its own fields, tau's kinds are unaffected, and an unregistered kind is refused.

### Guarantees at any level

Any repo in the chain may declare a guarantee, the base included, and no overlay above it may override it. A repo may also promote a policy it inherited to a guarantee for the overlays above it. The merge refuses an override of a guarantee, naming the repo that declared it.

### Ownership

A guarantee or a registry entry leaves its assurance with the repo that declared it, because no overlay above it can change it. A policy override, or a replaced driver, moves that assurance to the overlay that made it (TEP-0001 OV1).

### Rules are contributions too

Every rule in tau's governed docs has an id at rule granularity (`<doc-id>#<rule>`). Each rule is a **policy**, overridable with a stated reason, unless a repo in the chain marks it a **guarantee** (Decisions D1, D5). tau's guarantees are: one-way visibility, no secrets in the repo, the merge gate refusing an unreviewed change, and the error-kind and exit-code table.

## Mechanisms

### Pin

- An overlay pins **exactly one** repo beneath it, with the native command (`uv add "<repo> @ git+<url>@<tag-or-sha>#subdirectory=py"`) and a committed lockfile. The lockfile's commit is the pin; a tag is only a name for it.
- The chain's order is the dependency order. Nothing else declares it.
- Everything a repo exports to overlays is its **export surface**: the modules it lists as exported, the files under `<package>/export/`, and its `testing` extra (conformance suites, TEP-0001 OV2). A test builds the wheel and asserts every exported path is in it.

### Register

- An overlay declares one entry point in the group `tau.overlay`. It names a module whose `registration()` returns a typed, frozen record: the namespaces it claims, its actions, its drivers for ports, its topics and their payload schemas, and its config keys and flags.
- tau loads registrations in chain order and validates each as a contribution (guarantee, policy or registry). A duplicate is refused with exit 4 (`Conflict`), naming both registrations, unless it is a declared override of a policy.
- No hook framework. Each slot needs one ordered answer (one driver per port, one value per policy), not a fan-out call.

### Sync

- `tau overlay sync` writes every file under the pinned package's `export/` into `.tau/` in the overlay. `.tau/` is generated and gitignored; it is rebuilt by the overlay's setup task, and `tau overlay sync --check` runs in its gate. A committed copy would get hand-edited.
- On the **top overlay** of a machine, sync also generates the chain's user-level files: the agent harness and tau's config levels. These are never edited by hand.
- The host is the innermost layer. Its own values live in `host.toml` beside tau's generated config file, under the same rules as any overlay: each override names its reason, and a guarantee from any repo in the chain refuses it. Sync merges it last, so `--check` accepts its declared overrides; `--validate` (CI) leaves it out, because CI judges the chain, not a machine.
- `tau overlay check` validates the whole chain: registrations, overrides and the rendered rules.
- Both are idempotent: a second sync writes nothing, and `--check` exits 0 after sync and 1 after any hand edit.

## Extension points

| Extension point | What an overlay does | Mechanism | Kinds |
| --- | --- | --- | --- |
| **Actions** | Adds `<namespace>.<resource>.<verb>` actions. The CLI derives `tau <namespace> <resource> <verb>` from them (API standard), so an overlay needs no binary. A new registered verb meets tau's bar ("names a real-world transition CRUD would hide") and goes in the overlay's glossary | Register | Registry; tau's verbs and the exit-code table are guarantees |
| **Drivers** | Implements a tau port with its own driver, and runs tau's conformance suite for that port against it (TEP-0001 OV2) | Pin, register | Registry; replacing tau's driver is a policy override |
| **Schemas** | Unifies its own `.cue` files with `.tau/*.cue`: narrows tau's shapes and adds registry entries | Pin, sync | Guarantee, registry |
| **Lint configuration** | Extends tau's ruff configuration (`extend = ".tau/ruff.toml"`), instantiates tau's import-linter contract *types* for its own root package, and adds ast-grep rules from `.tau/` | Sync; import-linter loads contract types by dotted path, no file needed | Guarantee; a relaxation is an override with a reason |
| **Gate stages** | Its tasks and hooks call `tau gate` stages rather than copying them, and add stages of its own. CI, where an overlay has it, runs the same gate | Pin | Registry (stages); budgets are policies |
| **Docs and rules** | Adds its own governed docs; overrides a tau rule by its id with `overrides:` and a reason; resolves `depends_on` across the chain against the synced docs index | Sync, check | Policy or guarantee per rule; registry (its own docs) |
| **Agent harness** | Contributes skills, agents, rules, hooks and settings from its `harness/` directory | Sync (top overlay) | Registry by name; a same name needs a declared override |
| **Topics** | Claims a namespace for topics and CloudEvent types, with a payload schema per topic | Register | Registry; reserved topics (`member.*`, `label.*`, `state.*`) and `tau.*` types are guarantees |
| **Config and flags** | Adds config keys and flags, sets tau's policies, and contributes config levels | Register, sync | Policy or guarantee (values), registry (keys, flags) |

### Doc ids across a chain

TEP-0000 has each repo number its own TEPs and ADRs, so `tep-0001` can exist in tau and in every overlay. Numbers are never coordinated across repos: tau can't know an overlay's numbers (ADR-0001 rule 1), and a shared range would have to name them.

- **Bare ids are local.** Within a repo an id is bare (`tep-0001`) and always means that repo's own doc. A bare id never falls through to a repo beneath it, so an overlay that later files its own `tep-0001` can't silently rebind an earlier citation.
- **Qualified ids cross the chain.** A citation of another repo's doc is qualified by that repo's distribution name: `tau:tep-0001`. A rule adds its anchor: `tau:workflow-git-and-github#stack-first`. Distribution names are already unique within one lockfile, so the qualifier needs no registry of its own. Harness items use the same qualifier (`overrides: tau:<name>`).
- **Qualified ids point down.** The named repo must be in the citing repo's lock. `docs:check` resolves the id against that repo's synced docs index at the pinned commit (TEP-0001 OV3). An id that names a repo above or beside, or a doc missing at the pin, fails.
- **tau writes no qualifiers.** Its own ids stay bare, and it never cites a repo above it.
- **Grammar.** `[<repo>:]<doc-id>[#<anchor>]`, each part `[a-z0-9]+(-[a-z0-9]+)*`. As a CUE pattern it accepts `tau:tep-0001` and `adr-0003#rule-2`, and refuses `Tau:tep-0001`, `tau::tep-0001`, `tau:tep_0001` and `tau:`.
- **In prose**, name the repo when it isn't obvious: "tau's TEP-0002".

### What agents read

Sync renders `.tau/AGENTS.md` from tau's `AGENTS.md`, with each overridden rule **replaced** by a one-line pointer to the overlay's rule. The overlay's own `AGENTS.md` opens with its charter and imports the rendered file. A session never sees two answers to one question.

### The agent harness

- Sync collects each repo's `harness/` in chain order, and generates the top overlay's user-level harness from it.
- The same name in two repos is refused unless the higher one's front matter says `overrides: <repo>:<name>`; then the higher one is used and the lower one is not.
- To extend rather than replace, a higher item refers to the lower one's synced path. The harness has no inheritance of its own, so composition by reference is the only extend.
- Settings merge as the harness merges them itself: lists add, and a scalar takes the highest repo's value, with the same declared-override rule.
- Path-scoped rules keep an overlay's domain rules to the projects they are for.

### Deny-lists

tau's leak check must refuse terms tau can't know (ADR-0001 rule 3). Each overlay contributes its terms to a `leaks.deny` config key through sync, and tau's pre-commit check reads it from its config levels. tau's public CI can't see a private list, so **this guarantee is local**: it holds on every machine where the overlay is installed, and nowhere else.

## Breaking changes

- An overlay sees nothing until it bumps its pin. A bump is: change the pin, `tau overlay sync`, `tau overlay check`, the type check, and the conformance suites whose contract changed (TEP-0001 OV4).
- What fails, at the cheapest rung: the type checker (a driver no longer satisfies a port's `Protocol`); `tau overlay check` (an override names a removed id, a registration no longer validates); a conformance suite (behavior changed).
- tau can't see an overlay's call sites, so the deprecation workflow's caller audit can't cross the boundary. Instead, a diff of tau's **export surface** that the commit doesn't mark breaking (`!`) fails tau's commit check.
- No compatibility shims (REQ-6). The bump and its fixes land together in the overlay.
- A break on a bump that tau didn't mark breaking is a miss filed against tau, naming no overlay (TEP-0001 OV5).

## Diagrams

### The chain

```mermaid
flowchart BT
  base["base (tau)<br/>names no overlay"]
  a["overlay A<br/>pins base"]
  b["overlay B<br/>pins A"]
  user["machine's user-level files<br/>(generated by sync)"]
  a -- pin --> base
  b -- pin --> a
  b -- "sync (top overlay)" --> user
```

### One extension point

```mermaid
flowchart LR
  C["Collect<br/>in chain order"] --> K["Classify<br/>guarantee, policy, registry"]
  K --> V{"Validate"}
  V -- "override of a guarantee,<br/>undeclared override,<br/>namespace clash" --> X["Refuse<br/>exit 4, naming both sources"]
  V -- ok --> M["Merge<br/>guarantees hold<br/>declared overrides win<br/>registries union"]
  M --> R["Runtime result"]
  M --> F["Generated files"]
```

## Model obligations (before building)

The merge is a pure function over the chain and its contributions, so it lives in `domain/` and gets a Z3 model with seeded bugs, plus a stateful Hypothesis test.

| Id | Invariant | Seeded bug the model must catch |
| --- | --- | --- |
| **OI1** | Guarantees hold upward: a key guaranteed by a repo has that repo's value in every overlay above it | The merge lets a more specific overlay's declared override replace a guaranteed value |
| **OI2** | Registries are order-free: with disjoint namespaces the result is the same for every order; with a clash every order refuses | Merge by dict update, so the last writer wins |
| **OI3** | Only declared overrides take effect: a differing value with no declaration is refused | An undeclared config value is accepted |
| **OI4** | The base is ignorant: adding or removing an overlay leaves tau's own result unchanged | A special case keyed on an overlay's name |
| **OI5** | Sync is idempotent and checkable | Sync appends; `--check` compares timestamps, not content |

## Rollout

One `gh stack` in tau, on TEP-0000:

1. This TEP, with the glossary entries in its front matter.
2. The export surface: `py/tau/export/`, the `testing` extra, and a test that the built wheel holds every exported path.
3. The merge in `domain/`, its model (OI1 to OI5), then `tau overlay sync` and `tau overlay check`.
4. Registration: the `tau.overlay` group, and the derived CLI.
5. Rule ids, `overrides:` in the front-matter schema, `kind` as a registry under `#DocFrontMatter`'s closed disjunction, and the rendered `AGENTS.md`.
6. The deny-list config key, and the export-surface diff in the commit check.
7. A tag, once the first overlay needs a name for its pin.

Each step is red-green, and the first overlay that adopts each step is its acceptance test.

## Minimalism test

- **Value.** It removes observed failures: a pinned package that can carry only code, so an overlay would copy every rule, schema and config, and the copies would drift (the installed wheel holds only `py/tau/`, Motivation 2); harness files of the same name replacing each other with no report (Motivation 3); and an override that left agents reading two answers to one question, a review Blocker on ADR-0001's own amendment (Motivation 4).
- **No added steps.** tau's routine work gains none: the export-surface diff runs inside the existing commit check. An overlay's routine work gains none: sync runs in its setup task, `--check` runs inside its gate, and `tau overlay check` runs in the gate and at a pin bump, which is already a deliberate step. Copying tau's files by hand at every bump, and reconciling the copies, goes away.
- **Removable.** Each check names what to delete if it never catches anything, judged from TEP-0001's run records:
  - `tau overlay check`: if a year of gate runs and pin bumps across every overlay shows it never refused a contribution that the type checker, `cue vet` or a conformance suite didn't also refuse, delete it and keep those.
  - The export-surface diff: if a year passes in which it never fails a commit and no miss is filed against tau for a break on a bump (TEP-0001 OV5), delete it. Misses filed under OV5 then remain the only signal.
  - `tau overlay sync --check`: if a year shows no drift, drop it from the gate. Sync itself stays: it is how the exported files reach an overlay.
  - The deny-list config key: if no overlay sets `leaks.deny` within a year of this TEP's acceptance, delete the key and its read in the leak check.

## Stale files outside the governed docs

The governed docs this TEP makes stale are listed in `makes_stale`. These other files change with it too:

- `GLOSSARY.md`: the `glossary` entries in this TEP's front matter. **Overlay** and **Namespace** replace their current rows; the rest are new, in Repository & Delivery.
- `schemas/doc-frontmatter.cue`: `#DocFrontMatter: #TEP | #ADR | #OtherDoc` stays a closed disjunction, but the `kind` enum in `_docFields` becomes a registry, so `#OtherDoc` admits an overlay's registered kinds and the overlay narrows `#OtherDoc` for its own fields. Also `overrides`, a guarantee-or-policy marker, and the qualified-id grammar for `depends_on`, `supersedes`, `makes_stale` and `overrides`.
- `lefthook.yml` `no-commit-main`: a gate stage reading a delivery policy.
- `py/pyproject.toml`: import-linter contracts become contract types, and the exported files move under `py/tau/export/`.
- `py/tau/entrypoints/cli.py`: hand-written dispatch, closed to overlays.
- Docstrings naming `tau-gov`: `py/tau/adapters/templates.py:1`, `py/tau/templates/__init__.py:1`, `py/tests/test_homebrew.py:1`.

What changes in each governed doc:

- `adr-0001`: "How an overlay plugs in is not settled yet" (this TEP settles it) and rule 3's "No hook for that exists yet" (the deny-list config key). Also the naming (D2), rule 2's polarity (D1), the `tau-gov` pin and the `tau-*` packages row: PR #135 carries those fixes, so if it merges first they are already done; if it doesn't, this TEP's first rollout step makes them.
- `tep-0000` (Numbering): "How names stay distinct across an overlay chain is the overlay TEP's to define" can point to this TEP's "Doc ids across a chain".
- `workflow-git-and-github`: lines 25-32 call stacked PRs "layers", against the glossary's **Stacked PR**; lines 20-21 use `tau-core` as a scope example.
- `workflow-pr-review`: line 28 calls a stacked PR a "layer".
- `workflow-releases-and-deprecation`: the Deprecation Lifecycle gains the export-surface diff.
- `standard-api-and-entrypoints`: actions may come from overlays.
- `standard-testing-and-ci`: conformance suites ship in the `testing` extra (with TEP-0001).
- `model-0001-software-channels`: line 16 names `tau-core`.

## Decisions

- **D1** Rule polarity: every rule is a policy, overridable with a stated reason, unless a repo in the chain marks it a guarantee. The alternative, locked unless marked, was rejected: tau would have to foresee every override, and override is first-class (ADR-0001 rule 2).
- **D5** Guarantees and policies replace "narrow constraints, override defaults" (the owner's review). An overlay often needs to move a value either way for its own repo, not only narrow it. A policy override is declared with a reason, and the sync records it. Guarantees are possible in any repo of the chain and prevent override by every overlay above it; a repo may promote a policy it inherited to a guarantee. Examples of policies an overlay moves for its own repo:
  - the T1 time budget, raised for a large suite;
  - an older toolchain pin;
  - private names, allowed in private overlays where the base's leak check forbids them;
  - work-domain terms outside the base's vocabulary registry;
  - another project's review and merge process;
  - agent permissions.
- **D2** Names: tau is the base, the repos above it are overlays, the ordered set is the overlay chain; never "layer" for a repo (a hexagonal code layer) or "stack" (a PR stack). The code-level case is a registration, not a "plugin". **Layer** and **Channel** keep their meanings and are never used for repos or the bus.
- **D3** tau's planning records live outside tau, because they quote private sessions. tau holds only what it publishes: TEPs and ADRs.
- **D4** Doc ids across a chain: each repo numbers its own (TEP-0000), bare ids are local, and a citation down the chain is qualified by the owning repo's distribution name. Rejected: a repo prefix inside the number (`<repo>-tep-0001`), which breaks TEP-0000's `tep-NNNN` id and must change if a repo is renamed; and number ranges per repo, which the base would have to allocate, naming its overlays.

## References

Each was checked against its documentation on 2026-12-09; CUE's behavior was also run with CUE v0.18.0.

- CUE: [the logic of CUE](https://cuelang.org/docs/concept/the-logic-of-cue/) (defaults; a concrete value is final), [modules](https://cuelang.org/docs/reference/modules/) (fetched from OCI registries only, which is why the base ships `.cue` files in its package instead).
- Kustomize: [glossary, base and overlay](https://kubectl.docs.kubernetes.io/references/kustomize/glossary/): "A base has no knowledge of the overlays that refer to it." Kustomize lets an overlay patch any field; this TEP allows only declared overrides of policies.
- Python: [entry points specification](https://packaging.python.org/en/latest/specifications/entry-points/): on a duplicate name, "the consumer decides". Here the consumer refuses it.
- pytest and pluggy: [writing plugins](https://docs.pytest.org/en/stable/how-to/writing_plugins.html), [pluggy](https://pluggy.readthedocs.io/en/stable/). Considered and not used: call order follows registration, not chain order.
- Ruff: [`extend`](https://docs.astral.sh/ruff/settings/#extend) takes "A path to a local `pyproject.toml` or `ruff.toml` file", which is why sync writes `.tau/`.
- import-linter: [custom contract types](https://import-linter.readthedocs.io/en/stable/custom_contract_types/), loaded by dotted path from any installed package.
- ESLint: [shareable configs](https://eslint.org/docs/latest/extend/shareable-configs): configuration travels inside a versioned package.
- Nix: [overlays](https://nixos.org/manual/nixpkgs/stable/#chap-overlays): ordered, `final: prev:`. Cited for order-sensitive composition only.
- GitHub Actions: [reusing workflows](https://docs.github.com/en/actions/sharing-automations/reusing-workflows): "Using the commit SHA is the safest option."
- Claude Code: [skills](https://code.claude.com/docs/en/skills), [settings](https://code.claude.com/docs/en/settings), [plugins](https://code.claude.com/docs/en/plugins/overview). Plugin skills are namespaced and can't override; list settings merge across scopes.
