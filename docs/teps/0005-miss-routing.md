---
id: tep-0005
kind: tep
status: draft
title: Miss Routing and Repair
applies_to: repo
depends_on:
  - tep-0000
  - tep-0001
  - tep-0002
  - tep-0003
occurrences:
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/issues/61
    note: "A non-blocking review note was dropped instead of harvested, again. The fix lived only as prose, so it recurred."
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/issues/181
    note: "Restacked stacked branches lost their approval. The rule that should have kept it was general, but it was first written down as an overlay's process note."
  - date: 2026-12-10
    ref: https://github.com/e0da/tau/pull/161
    note: "A gate started from a git hook leaked the hook's GIT_DIR into tests it ran. An overlay had already fixed the same class in its own code; the base had not, because the fix was never routed out."
check: mise run miss:check
glossary:
  - term: Ring
    definition: "A repo's place in an overlay chain, named from the outside in: the base is the outermost ring, and each overlay is one ring further in. A rule in an outer ring reaches every ring inside it."
  - term: Miss record
    definition: "One GitHub issue labelled `miss`, in the ring where the miss's fix lives. It holds the observed behavior, the expected behavior, the ring decision, and the check that fails first. Records in other rings link to it and never copy it."
  - term: Ring decision
    definition: "The litmus answers that place a miss's fix: the outermost ring whose code can hold the check once every private value is config, plus the ring of each value."
  - term: Promotion
    definition: "Moving a miss's fix one or more rings outward, after its cause recurs in a ring the current fix cannot reach. Proposed by a check, decided by a person, never inward."
---

# TEP-0005: Miss Routing and Repair

## Summary

A **miss** (TEP-0003: an escaped defect) is repaired in the **outermost ring** where its cause can be fixed, so the fix reaches every ring inside it. Each miss has one **miss record**, a GitHub issue in that ring's repo, and its fix is a check that fails first. Guidance composes through the overlay chain (TEP-0002): outer rings set rules, inner rings narrow or add and never contradict. A periodic check promotes a miss outward when its cause recurs in a ring its fix doesn't reach.

## Motivation

The owner: misses "should also be scoped so guidance is most effective with maximum possible impact rather than concentrated in innermost ring."

Today a miss is fixed where it was noticed, which is usually the innermost ring: the overlay closest to the work. Three failures follow:

1. **A general fix is trapped in an inner ring.** A rule that would help every project lives only in the overlay that noticed it. The base and other overlays repeat the miss. (#161: an overlay already dropped all `GIT_*` from its gate's subprocesses; the base hadn't.)
2. **A fix is prose, so it recurs.** A rule written as a note or a memory prevents nothing. (#61: notes were dropped twice.)
3. **Copies drift.** The same rule written into two rings diverges, and nobody knows which is current.

## Requirements

- **REQ-1** Each miss is repaired in the outermost ring whose code can hold its check, once every private value is moved to config (TEP-0002). Each value stays in the ring its own litmus test picks.
- **REQ-2** Each miss has exactly one miss record, in the ring that holds its fix. Other rings link to it and never copy it.
- **REQ-3** A miss record closes only when its check exists, failed first, and runs in a gate (TEP-0000's red-green rule). A rule in prose alone never closes a miss.
- **REQ-4** Guidance composes outer to inner. An inner ring may narrow a constraint or add a rule; it never contradicts an outer constraint and overrides only a declared default (TEP-0002).
- **REQ-5** A miss is promoted outward when its cause recurs in a ring its fix doesn't reach. A check proposes the promotion; a person decides it, because moving guidance changes what every agent reads. A fix never moves inward.
- **REQ-7** Misses and harvested review notes use one label scheme in every ring's repo: `miss`, `nit`, and `promotion`.
- **REQ-6** A miss record in the base names no overlay and quotes no private words (the public boundary). Private context lives in the inner ring's linking record.

## Routing

Apply the litmus tests to the miss's **cause**, the check that should have caught it, outermost ring first. The first yes wins.

| Ring | The fix belongs here when |
| :--- | :--- |
| **Base** | With its private values moved to config, the check is free of anything private, and a stranger with their own config would want it. |
| **Personal overlay** | It is about the owner's own machines, accounts, identities or preferences, and would still be true if the work context disappeared. |
| **Work overlay** | It would be deleted if the work context disappeared: its repos, terms, people, workflow or data. |

Judge the software and its values separately. A check's code goes as far out as it can. The values it reads, such as a repo list, a token command or a threshold, go in the ring their own test picks, as config.

**Where it was noticed is not where it belongs.** Most misses are noticed in the innermost ring and belong further out.

## The miss record

A GitHub issue in the owning ring's repo, labelled `miss`, in #61's format plus the ring decision:

- **Fingerprint**: a stable lowercase slug naming the miss class (for example, `git-hook-env-leak`), shared by the owning record and any linking records.
- **Observed behavior**: what went wrong, with links. Quote the owner's words exactly when the ring is private; in the base, describe it generically.
- **Expected behavior.**
- **Stage that let it through**, and **why its check didn't fire.**
- **Ring decision**: the three litmus answers, and where each config value lives.
- **Corrective action**: the check, at the lowest rung of TEP-0001's ladder that would have caught it, named so it can fail first.
- **Evidence**: `red_run` (link and timestamp of the named check failing before the fix) and `green_run` (link and timestamp of the check passing after the fix), required before the record closes (cf. TEP-0000's `evidence`).
- **Occurrences**: appended, never edited (TEP-0000).

Any other ring that saw the miss keeps at most a short linking record carrying the same `fingerprint` and a `canonical: <owner/repo#number>` pointer to the owning record (omitting the ring decision and corrective action), holding only its own private context and its config values.

## Composition

Agent guidance is a TEP-0002 contribution at the agent-harness extension point. `tau overlay sync` generates each machine's guidance from the chain, outer to inner:

1. The base: principles and constraints for every project.
2. The personal overlay: the owner's preferences, narrowing the base or adding to it.
3. The work overlay: the work context's rules, narrowing or adding.

An agent working in a ring reads that ring's chain, so a fix placed further out reaches more agents. A contradiction between rings is a sync error, not a judgment call.

## Promotion

A periodic check (`miss:check`, nightly) reads every open and recently closed miss record across the repos listed in the active TEP-0002 overlay chain config (supplied locally or on a private CI host; public base CI knows no overlays and holds no private deny-lists under TEP-0002 `OI4`, so cross-ring checks and deny-list checks run per configured chain rather than in public base CI alone):

- It ranks open misses by **occurrences** and by **reach**: the number of rings whose agents could repeat the miss. The top of the list is the next corrective-action work.
- It **proposes a promotion** for a miss whose cause recurs in a ring outside its fix's reach: a new occurrence filed in, or linked from, a ring the fix can't see. The proposal is an issue labelled `promotion` in the outer ring. It never moves a rule itself. Once a person accepts it, the record opens in the outer ring, the inner record becomes a link, and the inner copy of the rule is removed.
- It fails on a miss record with no named check, on a closed record whose `red_run` is missing or does not precede its `green_run`, and on a TEP-0002 rule ID (`<doc-id>#<rule>`) defined in more than one ring.

## Worked examples

Recent misses, sorted by the ring their fix belongs in. Most were noticed in an inner ring.

| Miss | Noticed in | Belongs in | Check that fails first |
| :--- | :--- | :--- | :--- |
| A non-blocking review note was dropped instead of harvested (#61, twice) | Work overlay | **Base** | `pr:ready` refuses while a review's non-blocking notes have no linked `nit` issue |
| Restacked stacked branches lost their approval despite an unchanged patch (#181) | Base | **Base** | `pr sync` carries the review App's approval by patch-id; tested on a dismissed approval |
| A gate run from a git hook leaked the hook's git env into the tests it ran (#161) | Work overlay | **Base** | The decoy-repo test: a check never acts on the repo a hook names |
| The reviewer reran CI instead of reviewing the change | Base | **Base** | The review standard's rule 2; a brief that asks for check runs is refused |
| A PR reached the owner before its agent review | Work overlay | **Base** | The queue lists a PR for the owner only with a non-author approval at its head |
| Hooks that are off looked the same as hooks that pass | Work overlay | **Base** | A doctor step fails when a repo with hooks has `core.hooksPath` unset |
| Executables were added outside the package | Work overlay | **Base** | #167: a test fails on a loose executable |
| A recorded decision said more than the quote it cites | Work overlay | **Base** (the provenance tool) | The provenance check requires an entailment verdict on every decision |
| A request was applied to every repo the owner has | Personal overlay | **Base** code, **personal** value | A brief touching repos outside the configured project set needs them named; the set is personal config |
| Two agents shared one checkout and clobbered each other | Work overlay | **Base** code, **personal** value | A hook refuses an agent commit outside the configured agent roots; the roots are personal config |
| A tool failed on one machine and was installed another way | Personal overlay | **Base** code, **personal** value | A doctor step fails when a toolchain manager is older than its configured floor; the floor is personal config |
| A ticket was estimated without reading the team's guide | Work overlay | **Work** | The ticket draft check fails a body longer than the guide allows for its estimate |
| An open PR drifted into conflicts when the main line moved | Work overlay | **Base** code, **work** value | A check fails on a `CONFLICTING` open PR against its target branch; the restack command is work config |

Twelve of the thirteen belong in the base. Fixed where they were noticed, each would have reached one ring.

## Model obligations (before building)

Invariants for `miss:check`, as properties over generated chains and records (checked per configured TEP-0002 overlay chain; cross-ring and deny-list invariants `M1`, `M3`, `M5` hold locally or in private chain CI, not in public base CI alone):

- **M1** Every open miss record has exactly one owning ring, and no other ring holds a record with the same `fingerprint` that lacks a `canonical` link to that owning record.
- **M2** Promotion only moves outward: a record's ring index never increases.
- **M3** A base record names no overlay (the deny-list check of TEP-0002, run against the chain's deny-list).
- **M4** A record is closed only if its `evidence.red_run` precedes its `evidence.green_run`.
- **M5** A TEP-0002 rule ID (`<doc-id>#<rule>`) is defined in at most one ring of a chain.

## Rollout

1. Add the `miss`, `nit` and `promotion` labels to each ring's repo, and a miss issue template in #61's format plus the ring decision.
2. Re-file the worked examples' open misses in their owning rings, with inner records reduced to links.
3. Build `miss:check` red first: it fails on today's chain, because rules are duplicated and records name no check. It goes green as step 2 lands.
4. Add `miss:check` to the nightly audit catalog (the audits design).
5. Route every new miss by this TEP. The routing questions go in the corrective-action guidance at the base.

## Minimalism test

1. **Value:** each occurrence above, and twelve of thirteen worked examples, are fixes stranded in the wrong ring.
2. **No added steps:** filing a miss already happens. This changes where it is filed and adds three litmus answers. Duplicate rules and repeated misses go away.
3. **Removable:** if a year passes in which `miss:check` never proposes a promotion or flags a duplicate rule, delete the check and keep the routing table as guidance.

## Decisions

- Placement follows the cause, not where the miss was noticed.
- One record per miss, in the owning ring. Other rings link and never copy.
- Fixes move outward only, by a proposal a person accepts.
- One label scheme in every ring: `miss`, `nit`, `promotion`.

## References

- ISO 9001:2015 §10.2, nonconformity and corrective action.
- TEP-0000 (filing, occurrences, red-green promotion), TEP-0001 (the corrective-action ladder, REQ-9), TEP-0002 (overlays, contributions, deny-lists), TEP-0003 (miss, record).
- #61: the harvestable note format.
