---
id: tep-3
kind: tep
status: accepted
title: Vocabulary
applies_to: repo
depends_on:
  - tep-11
  - tep-1
  - tep-2
  - standard-api-and-entrypoints
occurrences:
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/pull/143
    note: GLOSSARY.md promised a test that fails when a public app/ function's name is not a registered verb. No such test existed, and 17 functions broke the rule.
  - date: 2026-12-10
    ref: py/tau/domain/config.py, py/tau/adapters/config.py, docs/models/0004-config-precedence.md
    note: Config precedence is called "layers" and "tiers", but the glossary gives layer to hexagonal code and TEP-1 gives tier to gate timing.
  - date: 2026-12-10
    ref: GLOSSARY.md (Bus; Agent Mail)
    note: Mailbox means the store of every agent's inbox in agent mail, and a member's reserved topics on the bus.
  - date: 2026-12-10
    ref: tep-1 review
    note: Receipt, review receipt and claim were three names for one record. A run record and a run TypeID name different units.
check: py/tests/test_architecture.py::test_public_app_functions_are_registered_verbs
glossary:
  - term: Primitive
    definition: "One of the words every other term is built from. A term is a primitive, a qualifier plus a primitive, or a domain noun. The primitives are registered in schemas/vocabulary.cue."
  - term: Head noun
    definition: "A term's last word: the primitive it is. A term inherits its head noun's definition and rules (C1)."
  - term: Derivation
    definition: "The fixed mapping from a resource noun to every name derived from it: module, action, CLI, TypeID prefix, CUE definition, CloudEvent type, topic, collection, message (C4)."
  - term: Record
    definition: "One typed, immutable entry with an id and a time. It is appended, never edited; a change is a new record that supersedes it."
  - term: Log
    definition: "An append-only, time-ordered sequence of records of one kind. Every log exports as JSONL."
  - term: Id
    definition: "A TypeID: <prefix>_<UUIDv7>. The prefix is the full noun of what the id names, registered in schemas/vocabulary.cue."
  - term: Digest
    definition: "The hash of exact bytes. It names content, not a location."
  - term: Key
    definition: "A name that addresses one value in a store or cache."
  - term: Subject
    definition: "What a record or verdict is about. NATS's subject is a different word, kept inside its adapter."
  - term: Verdict
    definition: "The outcome of judging a subject: one value from a closed set that belongs to the kind of judging. Always qualified by that kind: review verdict, test verdict, entailment verdict."
  - term: Review
    definition: "A GitHub pull request review: an author, a commit_id and a review verdict. GitHub keeps the record; tau keeps no copy."
  - term: Review verdict
    definition: "A review's outcome, one of GitHub's review states: APPROVED, CHANGES_REQUESTED, COMMENTED or DISMISSED. GitHub's field name, state, stays inside the forge adapter (C9)."
  - term: Approval
    definition: "A review whose verdict is APPROVED, by someone other than the pull request's author. On a pull request into main, GitHub's ruleset keeps it current while its commit_id's change kind to the head is NO_CHANGE, NO_CODE_CHANGE or TRIVIAL_REBASE. On a stacked pull request, GitHub gives no review decision, so tau's gate keeps it current while the pull request's own diff at its commit_id has the same `git patch-id --verbatim` as the diff at the head, and stale otherwise."
  - term: Change kind
    definition: "Gerrit's classification of how a commit differs from a reviewed one: NO_CHANGE, NO_CODE_CHANGE, TRIVIAL_REBASE or REWORK. In tau, GitHub's ruleset applies it on main; on a stacked pull request, tau's gate tells REWORK from the rest by comparing `git patch-id --verbatim`."
  - term: Tier
    definition: "When a gate runs, one of T1 to T5 (TEP-1), each with a budget."
  - term: Registry
    definition: "A CUE map of named entries that grows only by new entries under an owned name (TEP-2); an existing entry never changes."
  - term: Event word
    definition: "A registered past participle naming what happened to a resource (created, updated, deleted, changed). The last segment of a CloudEvent type. No event word is a resource noun."
  - term: Store
    definition: "A durable place where records or values live, and the authority for them."
  - term: Cache
    definition: "Values derived from a source and reused while their key is unchanged. Discardable; never the only copy."
  - term: Source
    definition: "What a derived thing is taken from: the code a build compiles, the store a cache copies, the document a quote cites. Kept with its digests, so the derivation can be checked."
  - term: Pin
    definition: "A reference fixed to one exact version: a commit, or a tool's exact version. A tag only names a pin; a pin bump moves one."
  - term: Sync
    definition: "Make a target match its source, idempotently. --check reports drift without writing."
  - term: Run
    definition: "One execution of a named unit of work, always named by its unit: trigger run, gate run."
  - term: Check
    definition: "A read-only validation that ends in pass or fail, with a report."
  - term: Gate
    definition: "A check that blocks a transition (commit, push, ready, merge) until it passes."
  - term: Owner
    definition: "The one party accountable for a named thing, always written with that thing: guarantee owner, namespace owner."
  - term: Operator
    definition: "The person who runs tau and controls its stores and config."
  - term: Maintainer
    definition: "The person who approves and merges a change (GitHub's word)."
  - term: Miss
    definition: "An escaped defect: a defect a later check or a person caught that an earlier gate should have. Its fix is a corrective action."
  - term: Config level
    definition: "One of config's precedence levels (Default, File, Env, Override, Context). Formerly config layer and config tier."
  - term: Package kind
    definition: "A package's shape: script, tool or service. Formerly archetype."
  - term: At-most-once processing
    definition: "A member takes each message id at most once, even when the transport redelivers after its dedupe window. Formerly take once."
  - term: Gate run
    definition: "One run of a gate at a tier. Its record is a gate run record. Formerly TEP-1's tier run."
  - term: Nit
    definition: "A non-blocking review finding. A review ranks each finding Blocker or Nit. Formerly Note."
  - term: Runtime
    definition: "A language and its toolchain, one workspace each (py/, rs/, ex/). Formerly substrate."
makes_stale:
  - tep-11
  - tep-1
  - tep-2
  - adr-0003
  - standard-testing-and-ci
  - standard-api-and-entrypoints
  - standard-formats
  - guide-pr-review
  - adr-0002
  - model-0004-config-precedence
  - model-0006-agent-mail
  - model-0007-bus
  - principle-engineering
---

# TEP-3: Vocabulary

## Summary

tau names things by composing a small set of **primitives**, the way Rails' `ActiveSupport::Inflector` derives a table, a class and a foreign key from one noun. This TEP names the primitives, gives the rules that compose them into terms, and fixes a **derivation**: from one resource noun, every other name follows mechanically. Each word has exactly one meaning across tau and every overlay above it.

The vocabulary moves out of hand-kept prose into a typed registry, `schemas/vocabulary.cue`. GLOSSARY.md is rendered from it, and four checks read it: the verb check, the TypeID prefix check, the derivation check and the glossary lint. A former name is recorded on the term that replaced it, and that record forbids the old word, so a rename is traceable and can't creep back.

## Motivation

Each failure below is in `occurrences`. To re-run the counts on `main`: `git grep -i -w -c <word> origin/main -- py docs GLOSSARY.md .github`.

1. **A rule with no check.** GLOSSARY.md says "A test fails when a public `app/` function's name is not a registered verb." No test did, and 17 functions break the rule (`subscribe`, `set_state`, `stats`, `emit`, `formula`, `find_root`, `ready_pr_guarded` and ten more). The CLI follows them: `tau bus get <key>` names no resource. PR #143 adds the check, red on `main`.
2. **One word, two meanings.** *Layer* means a hexagonal code layer in the glossary and a config precedence level in `config.py` (9 uses). *Tier* means TEP-1's gate timing and also config precedence (5 uses) and a package's "complexity tier". *Mailbox* means agent mail's store of inboxes and a bus member's reserved topics (11 files). *Run* names a trigger run in the TypeID prefix `run` and a tier run in TEP-1.
3. **One meaning, several words.** *Receipt*, *review receipt* and *claim* were all one record (48 uses of *receipt* on `main`). The PR gate redesign replaces it with GitHub's own **review**, so tau keeps no record of its own. Abbreviated TypeID prefixes (`msg`, `rev`) sit beside full ones (`member`, `trace`).
4. **Metaphors where standard words exist.** *Hill-climb* (ISO 9001's corrective action) and *silent stop* (the lost-wakeup problem), both renamed in the branch beneath this TEP; *take once* (at-most-once processing), *substrate* (runtime), *computational impedance matching* (risk-based testing).

Nothing in tau stops any of these from recurring: the glossary is prose, and nothing reads it.

## Requirements

- **REQ-1** Each word has one meaning across the whole overlay chain. A second sense needs a different word.
- **REQ-2** Every derived name (module, action, CLI, TypeID prefix, CUE definition, CloudEvent type, topic, collection) is computed from its resource noun, never chosen by hand.
- **REQ-3** Every rule here that can be checked is checked by a gate. None is a reminder.
- **REQ-4** Every term cites its source: the standard it follows, or the doc that coined it.
- **REQ-5** A rename keeps its provenance: the old name stays traceable, and it can't come back by accident.
- **REQ-6** Overlays extend the vocabulary as a registry (TEP-2): they add terms and verbs, and never change tau's.
- **REQ-7** No shims. A rename migrates code, docs, CLI and stored ids in one stack.

## Primitives

Twenty-two primitives. Their definitions are in this TEP's `glossary`, or in GLOSSARY.md for the three already there (resource, verb, namespace). Each was already in use in at least two places with one sense, so none is invented. The table gives each one's source and the rule a term inherits when this primitive is its head noun.

### Data

| Primitive | Source | A term with this head noun must |
| :--- | :--- | :--- |
| **record** | Event sourcing; W3C PROV entities | Be immutable, with an id and a time; change only by superseding |
| **log** | Kreps, *The Log* (2013) | Be append-only and ordered; export as JSONL through the shared log query |
| **id** | TypeID spec v0.3; RFC 9562 | Use a registered, unabbreviated prefix |
| **digest** | OCI image spec; in-toto | Name exact bytes, never a path or a version |
| **key** | Key-value stores; Bazel action key | Address one value; say which store or cache it addresses |
| **subject** | RDF triple subject | Be what a record or verdict is about |
| **verdict** | NLI labels; test verdicts | Take one value from a closed set owned by its kind |
| **store** | Data store | Be the authority; never be rebuilt from a cache |
| **cache** | Bazel action cache | Be discardable, keyed and rebuilt from its source |
| **source** | Build and archival usage (source code, primary source) | Be kept with its digests; *freeze* is the verb that copies one in |

### Change and checking

| Primitive | Source | A term with this head noun must |
| :--- | :--- | :--- |
| **pin** | Lockfiles; TEP-2 | Name one exact version; a *pin bump* moves it |
| **sync** | Kubernetes reconcile loop | Be idempotent and offer `--check` |
| **run** | GitHub Actions *workflow run* | Name its unit (C7) |
| **check** | tau verb `check` | Be read-only and end in pass or fail |
| **gate** | Quality gate | Block a named transition until it passes |
| **tier** | CI presubmit, postsubmit, nightly and release stages; TEP-1 | Be one of T1 to T5, each with a budget |
| **owner** | RACI *accountable* | Be written with what it owns (C7); the person who runs tau is the **operator**, and the one who merges is the **maintainer** |
| **miss** | QA *escaped defect*; ISO 9001 §10.2 | Get a corrective action |

### Shape and extension

| Primitive | Source | A term with this head noun must |
| :--- | :--- | :--- |
| **resource**, **verb**, **namespace** | Google AIP-121, 122, 131–136 | Follow the derivation (C4): a singular resource noun, a verb from the registry, at most one namespace level |
| **registry** | CUE; TEP-2 | Grow only by new entries under an owned namespace; an existing entry never changes |

### Relations

A relation links a dependent record to what it depends on. It is snake_case, present tense, and runs from the dependent: `depends_on`, `supersedes`, `covers`, `makes_stale`. An inverse is derived (`superseded_by`), and a schema stores it only for lookup.

## Composition rules

**C1. The head noun decides.** A term's last word is its primitive, and the term inherits that primitive's rules. A *verdict record* is a record, a *telemetry store* is a store, a *result cache* is a cache. A term that breaks its head noun's rules has the wrong name or the wrong design: a "cache" that is the only copy is a store.

**C2. A qualifier names the unit or the kind, never a metaphor.** *Gate run*, *review verdict*, *guarantee owner*.

**C3. One word, one meaning, across the chain.** A qualifier narrows a meaning and never adds a second. A collision is resolved by a new word for one sense, not by context. CUE enforces this: an overlay that redefines a registered word fails unification.

**C4. One resource noun derives every name.** A resource noun is registered once and names one resource across tau and every overlay, whatever its namespace (C3): `bus.config` and a top-level `config` can't both exist. A namespace is itself a registered resource. So the names below that leave out the namespace still name exactly one resource. For resource `x`, its namespace `ns` if it has one, verb `v` from the verb registry and event word `e`:

| Derived name | Form | Example: `subscription` in `bus` |
| :--- | :--- | :--- |
| App module | `app/<ns>/<x>.py` for a child resource; `app/<x>/__init__.py` for a top-level one | `app/bus/subscription.py` |
| Action | `[<ns>.]<x>.<v>` | `bus.subscription.create` |
| CLI | `tau [<ns>] <x> <v>`, a snake_case noun in kebab-case (`git_hook` → `git-hook`) | `tau bus subscription create` |
| TypeID prefix | `<x>`, snake_case if two words | `subscription_01jf…` |
| CUE definition | `#<X>`, PascalCase | `#Subscription` |
| CloudEvent type | `tau.[<ns>.]<x>.<e>` | `tau.bus.subscription.created` |
| Reserved topic | `<x>.<id-or-key>` | `member.<member-id>` |
| Record, log | `<x> record`, `<x> log` | `subscription log` |
| Collection | the registered plural; `<x>s` only for a noun that doesn't end in s, x, z, ch, sh or y | `docs/teps/` |
| Not-found message | `no such <x>` | `no such subscription` |

A namespace is the parent resource (AIP-122), one level deep: a child resource has no children. Actions on a top-level resource live in `app/<x>/__init__.py` as `<x>.<v>`, so adding a child adds one file and moves nothing. The event word is always present and is never a resource noun, so a CloudEvent type parses from the right: event, resource, then the namespace if one is left. The namespace is never called a "domain" (the hexagonal layer).

**C5. A verb's output is named by its unit.** Running makes a *`<unit>` run*; judging makes a *`<kind>` verdict*, stored as a *verdict record* unless an outside system keeps it (GitHub keeps a review); freezing makes a *source*; pinning makes a *pin*. A sync that changes nothing writes nothing.

**C6. Relations follow the Relations rules above.** A stored inverse is `<verb>_by`.

**C7. No bare primitive where it has several units.** No bare *owner*, *run* or *verdict* in a rule, a field name or a heading. A field may drop the unit when its record supplies it: `run.duration`, `verdict.value`.

**C8. No abbreviations in derived names.** Write `message`, not `msg`, and `revision`, not `rev`. Initialisms that are standards in their own right are allowed, and the registry lists them: ADR, TEP, CAS, CI, JSONL, KV, PR, URL.

**C9. The standard's word, unless it clashes with a primitive.** When it does, the primitive wins, and the standard's word stays inside the adapter that speaks it, as NATS's *subject* and *stream* stay in `adapters/bus/nats.py`.

**C10. A kind is a field value, not a head noun.** Kinds of one record go in its `kind` field: a miss record's kind is `unsafe_selection`, `contract_gap` or `flaky_test`. The record's name ends in its primitive; its kinds needn't.

**C11. Review a section when it moves; otherwise log friction.** When a change adds or renames a term, or when observations accumulate on one, review that term's whole section: overlap, overload, a better organization. Otherwise use the vocabulary and log friction as an observation (a GitHub issue labelled `vocabulary`), one line, no fix. Refine on a pattern (two observations, or one miss), never by fishing.

## Collisions resolved

Each word keeps the one meaning in this table, and every other sense gets the new name shown.

| Word | Its one meaning | Other sense → new name |
| :--- | :--- | :--- |
| **tier** | Gate timing, T1 to T5 (TEP-1) | Config precedence → **config level**; package "complexity tier" → **package kind** |
| **layer** | A hexagonal code layer | Config layer → **config level**; `max_layer_lines` (a PR) → `max_pr_lines`; never a repo (TEP-2) |
| **owner** | Accountable party, always qualified | The person running tau → **operator**; "the human owner" in review → **maintainer** |
| **run** | One execution of a named unit | TEP-1's tier run → **gate run** (`#GateRunRecord`); TypeID `run` → `trigger_run`; *run log* → **trigger run log** |
| **conformance** | An implementation meets a named spec | TEP-1's class C → **architecture conformance**; *conformance fixtures* keep their name (cross-runtime parity) |
| **mailbox** | Agent mail's store of inboxes | The bus sense → **address** (renamed in the branch beneath this TEP) |
| **note** | (no review sense) | Review severity *Note* → **Nit**, matching TEP-11 step 1 |
| **archetype** | (retired) | Package archetype → **package kind** (C10: a `kind` field) |
| **verdict** | See Primitives | Receipt and review receipt → GitHub's **review**, whose verdict is a review state (the PR gate redesign beneath this TEP). *Verdict record* keeps only TEP-1's sense: a judged result outside a pull request |

## Renames

Every other rename this TEP makes:

| Former | New | Why |
| :--- | :--- | :--- |
| take once | at-most-once processing | Delivery guarantee vocabulary (Kafka, NATS) |
| substrate | runtime | The glossary's own *Workspace* row already says "runtime" |
| schema / interchange IR | schema | JSON Schema 2020-12; "IR" adds nothing |
| formula bundle | metapackage | Debian and Homebrew |
| capability matrix | support matrix | Common usage |
| computational impedance matching | risk-proportionate effort | ISTQB risk-based testing |
| private overlay | overlay | TEP-2 |
| TypeID `msg`, `rev`, `hook`, `run` | `message`, `revision`, `hook_decision`, `trigger_run` | C4, C8: the prefix is the full noun of what it names |
| `docs/adr/` | `docs/adrs/` | C4: every other collection directory is plural |
| `chatgpt.auth` | `chatgpt.session` | C8: `auth` abbreviates two words; the resource is the authenticated browser session |

And the 17 functions the verb check catches on `main`, renamed by derivation. The PR gate redesign beneath this TEP deletes one of them:

| Now | Becomes |
| :--- | :--- |
| `bus.subscribe`, `bus.unsubscribe`, `bus.subscriptions` | `bus.subscription.create`, `.delete`, `.list` |
| `bus.set_state` | `bus.state.update` |
| `bus.me` | `bus.member.get` (this pane's member) |
| `bus.settings` | `bus.connection.get` (its URL, user and leaf domain; `config` names tau's config) |
| `ci.emit`, `ci.stats` | `ci.telemetry.create`, `ci.telemetry.list` (the table is rendered by the entrypoint, since `app/` does no formatting) |
| `docs.index` | `docs.index.render` |
| `mail.hook` | `mail.hook.run` |
| `release.formula` | `release.formula.render` |
| `repo.find_root` | `repo.get` |
| `chatgpt.conversation.bundle` | `chatgpt.bundle.create` |
| `chatgpt.conversation.export_with_evaluator` | folded into `chatgpt.conversation.export`, or private if nothing outside calls it |
| `pr.ready_pr_guarded`, `pr.merge_stack_guarded` | folded into `pr.ready` and `pr.merge`, which take the forge port as a keyword-only parameter (TEP-4); `pr.verify_pr_merge_gates` was deleted by the PR gate redesign beneath this TEP |

`bus.get` and the verbs `join`, `leave`, `publish`, `send`, `drain` and `watch` already pass and move with their resources: `bus.state.get`, `bus.member.join`, `bus.message.publish`, `bus.inbox.drain`.

## The registry

`schemas/vocabulary.cue` holds the vocabulary. Each section is a TEP-2 registry:

```cue
_entry: {
	definition: string
	source: [string, ...string] // the standard it follows, or the doc that coined it
	replaces?: [...string]      // former names; each becomes a forbidden word
	never?: [...#Forbidden]     // other senses this word must not take
}
#Forbidden: {pattern: string, use: string}

#Primitive: {
	_entry
	plural?: string // when not <word>s
}
#Term: {
	_entry
	head:  string // its primitive, or "domain" for a domain noun
	group: string // its GLOSSARY.md section, a registered group
}
#Verb: {kind: "standard" | "registered", semantics: string}
#Resource: {
	parent?: string // its namespace: a top-level resource
	plural?: string // required when <name>s is not its plural
}

#Vocabulary: {
	primitives: [#Word]: #Primitive
	groups: [string]: {intro?: string & !=""} // GLOSSARY.md's sections, in order
	terms: [string]: #Term & {
		head:  "domain" | or([for p, _ in primitives {p}])
		group: or([for g, _ in groups {g}])
	}
	verbs: [#Identifier]: #Verb
	resources: [#Identifier]: #Resource
	events: [#Identifier]: {semantics: string}
	initialisms: [string]: {expands: string}
	id_prefixes: [#Identifier]~(P, _): {names: P & or([for r, _ in resources {r}])} // C4: the noun

	for n, r in resources {
		if n =~ "(s|x|z|ch|sh|y)$" {resources: (n): plural!: string}
		if r.parent != _|_ {resources: (r.parent): parent?: _|_} // one level deep
	}
	for e, _ in events {resources: (e)?: _|_} // no event word is a resource noun
}
```

This was run with CUE v0.18.0 (`cue vet -c`). The base vets. An overlay adding a term on a registered primitive vets. These are refused:
- an overlay that changes a primitive's definition (`conflicting values`);
- a term whose head noun isn't a primitive;
- an id prefix that names no registered resource (`msg`);
- a resource registered twice with two namespaces (`conflicting values`);
- a namespace that isn't a registered resource;
- a child of a child;
- a noun ending in s, x, z, ch, sh or y with no registered plural (`bus` must register `buses`);
- an event word that is also a resource noun;
- a term in a group that isn't registered;
- two resources that derive one collection (a registered plural equal to another noun's collection).

- `plural` is the inflection table: the derivation reads it, so an irregular plural is registered once.
- `replaces` is provenance. The rename is recorded on the term that won, and the glossary lint forbids the old word everywhere outside a quotation, the registry, GLOSSARY.md and this TEP, which list it.
- GLOSSARY.md is rendered from the registry by `tau docs glossary render`. `tau docs check` fails when the committed file differs. A TEP's `glossary` front matter holds terms it *proposes*; accepting the TEP moves them into the registry.

## Checks

| Check | What fails it | Reads |
| :--- | :--- | :--- |
| **Verb check** (PR #143) | A public `app/` function named by a word that isn't a registered verb | `verbs` |
| **Derivation check** | An `app/` module, CLI command, TypeID prefix or CloudEvent type literal that differs from C4's derivation of its resource noun; a command with no action; an action whose resource isn't registered. A resource's CUE definition joins the check when TEP-4's port schemas (`schemas/<port>.cue`) give a resource one: none has one yet | `resources`, `verbs`, `events`, `id_prefixes` |
| **TypeID prefix check** | A `TypeID(prefix=…)` naming an unregistered prefix | `id_prefixes` |
| **Glossary lint** | A forbidden word (from `replaces` or `never`) in a tracked file outside a Markdown blockquote and the three files that list every forbidden word: `schemas/vocabulary.cue`, GLOSSARY.md and this TEP; GLOSSARY.md out of date | the whole registry |

The derivation lives in `domain/vocabulary.py` as one pure function, `derive(resource, verb)`, over the loaded registry; the resource's entry supplies its namespace and plural. The CLI derivation and the checks both call it, so there is one implementation. Quotations are exempt from the glossary lint because a quotation is a record of what was said. C7 and C11 stay review rules, not lints: no check can tell *run* the noun from *runs* the verb in a heading, a field may drop its unit when its record supplies it, and deciding whether a section needs reorganization is a human/review judgment. When a quoted word is confusing, annotate it next to the quote rather than edit it.

## Provenance of renamed docs

The rename branch updates every governed doc to the current terms, retrospectives included. Each doc it rewrites gets one blockquote line under its title: `> Terms updated by TEP-3 (#<PR>): <old> → <new>, …`. The pull request number survives a squash merge, and git keeps the original. This replaces the "Written before the glossary renames" notes the term-renames branch beneath this TEP added to older retrospectives: those retrospectives are rewritten too, and their old words go. Frozen quotations are never rewritten.

## Model obligations (before building)

`derive` is pure, so its invariants get a Hypothesis property test over generated nouns and namespaces:

| Id | Invariant | Seeded bug the test must catch |
| :--- | :--- | :--- |
| **VI1** | Injective: distinct `(resource, verb)` pairs derive distinct actions and CLI paths; distinct `(resource, event)` pairs derive distinct CloudEvent types; distinct resources derive distinct modules, TypeID prefixes, CUE definitions, topics and collections | Namespace and resource joined with `_`, so `a_b.c` and `a.b_c` collide |
| **VI2** | Total over the registry: every registered resource, verb and event word derives every form | `derive` ignores a registered plural and appends `s` |
| **VI3** | Reversible: an action parses back to its `(resource, verb)`, and a CloudEvent type to its `(resource, event)` | A two-word resource split at the wrong underscore |

## Rollout

On the TEP stack, above the PR gate redesign:

1. This TEP.
2. `schemas/vocabulary.cue` with tau's primitives, terms, verbs, initialisms and id prefixes; `domain/vocabulary.py` with `derive` and its property tests; the verb check reads the registry instead of GLOSSARY.md's table; GLOSSARY.md is rendered.
3. The renames not already made beneath this TEP, all in one branch: the 16 functions left after the PR gate redesign, and their modules (C4), the CLI, the TypeID prefixes (a stored id keeps its prefix: a log is never edited, nothing reads an id's prefix, and the suffix alone makes it unique), and every doc. The verb check's `PREDATING_NON_VERBS` pin is deleted.
4. The derivation check, the TypeID prefix check and the glossary lint, each red on the branch beneath step 3 and green on step 3.

## Minimalism test

- **Value.** It removes observed failures: a written rule with no check and 17 names breaking it, four words with two meanings, and three names for one record (Motivation).
- **No added steps.** Naming a new action no longer needs a choice: the derivation makes it. Adding a term is one registry entry in place of a glossary row. The checks run inside `mise run check`, which already runs.
- **Removable.** If a year of gate runs shows that the glossary lint, the derivation check or the TypeID prefix check never failed a commit, delete that check and keep the registry. If no check reads a registry section, delete the section.

## Decisions

- **D1** The registry is CUE, not Markdown: overlays extend it by unification (TEP-2), and a redefinition fails without new code. GLOSSARY.md stays as the rendered view people read.
- **D2** A namespace is a parent resource (AIP-122), so a namespace's own actions and its children's derive the same way. Rejected: a namespace as a folder only, which leaves `release.plan` and `release.formula` with no rule between them.
- **D3** Former names are recorded on the new term (`replaces`), not in a separate rename log, so provenance and enforcement are one fact.
- **D4** TypeID prefixes are full nouns, and stored ids are rewritten once. Rejected: readers that accept both prefixes, a shim with no outside consumer (REQ-7).

## References

- Rails: [`ActiveSupport::Inflector`](https://api.rubyonrails.org/classes/ActiveSupport/Inflector.html), which derives `tableize`, `classify` and `foreign_key` from one word, with irregulars registered once.
- Google API Improvement Proposals: [AIP-121](https://google.aip.dev/121) (resource-oriented design), [AIP-122](https://google.aip.dev/122) (resource names and parents), [AIP-131 to 136](https://google.aip.dev/131) (standard and custom methods).
- [TypeID specification](https://github.com/jetify-com/typeid/tree/main/spec), v0.3; [RFC 9562](https://www.rfc-editor.org/rfc/rfc9562) (UUIDv7).
- CUE: [the logic of CUE](https://cuelang.org/docs/concept/the-logic-of-cue/) (unification; closed definitions).
- Jay Kreps, [The Log](https://engineering.linkedin.com/distributed-systems/log-what-every-software-engineer-should-know-about-real-time-datas-unifying) (2013).
- W3C [PROV-O](https://www.w3.org/TR/prov-o/) (entities, derivation).
- ISO 9001:2015 §10.2, nonconformity and corrective action.
- GitHub: [pull request reviews](https://docs.github.com/en/rest/pulls/reviews) (review states). Gerrit: [change kinds](https://gerrit.googlesource.com/gerrit/+/master/Documentation/config-labels.txt).
