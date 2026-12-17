---
id: tep-11
kind: tep
status: draft
title: The TEP Process
applies_to: repo
depends_on:
  - adr-0000
  - standard-formats
glossary:
  - term: TEP
    definition: Tau Enhancement Proposal. An idea for changing how tau works, filed early, that collects evidence until it is decided.
  - term: Occurrence
    definition: One dated, linked observation of the problem a TEP addresses or of the value it would add.
  - term: Escalation path
    definition: The five steps a piece of feedback can land on (nit, issue comment, issue, TEP, ADR); use the lowest that holds it.
makes_stale:
  - guide-pr-review
  - guide-git-and-github
---

# TEP-11: The TEP Process

## Summary

A **TEP** (Tau Enhancement Proposal) is the place to put an idea for changing tau without getting sidetracked by it. The bar to file is low: a TEP can say "here's an idea" and nothing more. An ADR says "here's what we're doing, because this is expensive to undo or violate"; a TEP comes before that, and most never become one.

A new TEP is a canonical GitHub issue in the owning repository filed via `tau issue create owner/repo --kind tep ...` (see `docs/guides/git-and-github.md#issue-filing`); legacy TEPs under `docs/teps/` remain markdown with YAML front matter validated by `#TEP` in `schemas/doc-frontmatter.cue` until [#385](https://github.com/e0da/tau/issues/385) completes. A TEP collects **occurrences** over time, and those are its statistics. It is promoted only through a **check that fails first**, and it must pass the **minimalism test**. Every later TEP cites this one. The name follows PEP, KEP and BIP, and avoids "RFC" so a TEP number never reads as an IETF RFC.

## Filing: the low bar

File a TEP when an idea would change how tau works (its code, process, tooling or agents) and you don't want to decide it now. Run `tau issue create owner/repo --kind tep --title "TEP: <short name>" --body-file tep.md` with one paragraph saying what the idea is (ordinary prose; no YAML front matter and no `docs/teps/` file). That's enough. Start the body with a `**Status:** draft` line; an issue-backed TEP records its lifecycle status (below) in that line, where a legacy TEP uses front matter.

Don't file a TEP for a single bug, a small fix or a nit: use a lower step (below).

## The escalation path

Feedback goes on the **lowest step that holds it**, and climbs only when evidence says it should.

| Step | Holds | Format |
| :--- | :--- | :--- |
| 1. Nit | A non-blocking note on a PR. | A harvestable review note, as [tau issue #61](https://github.com/e0da/tau/issues/61) defines. Dropped if nobody harvests it. |
| 2. Comment on an existing issue | Another occurrence of a known problem. | A comment with the date and a link. |
| 3. New issue | One concrete problem with a fix in sight. | #61's format: *Observed Behavior & Reproduction*, *Expected Behavior*, *Corrective Action*. |
| 4. TEP | An idea that changes how tau works, or a problem that needs evidence before anyone decides. | This document's schema. |
| 5. ADR | A decision that is expensive to undo or violate. | ADR-0000. |

Climb a step when the lower one can't hold it any more: repeated occurrences of an issue with no single fix make a TEP; an accepted TEP whose decision would be costly to reverse makes an ADR. Don't skip steps to look thorough.

Steps link both ways: an issue cites the TEP it supports, and the TEP lists that issue as an occurrence.

## Front matter (legacy file-backed TEPs)

This section applies only to legacy TEPs stored under `docs/teps/` until the historical cutover ([#385](https://github.com/e0da/tau/issues/385)) completes. New TEPs are ordinary prose GitHub issues with the `tep` label and do not use YAML front matter or `tep-NNNN` IDs.

`#TEP` narrows the shared doc fields:

| Field | Required | Meaning |
| :--- | :--- | :--- |
| `id` | yes | `tep-N` (unpadded integer, no leading zeros). |
| `kind` | yes | `tep`. |
| `status` | yes | See the lifecycle. |
| `title` | yes | A short name. |
| `applies_to`, `depends_on`, `supersedes`, `evidence` | no | As for every governed doc. `depends_on` cites `tep-11` and anything the TEP builds on. |
| `occurrences` | no | A list of `{date, ref, note?}`: each time the problem or the value was observed. |
| `check` | while `accepted` | The test or command that failed before the change and gates after it. |
| `superseded_by` | when `superseded` | The TEP or ADR that replaced it. |
| `glossary` | no | `{term, definition}` entries the TEP adds or changes. |
| `makes_stale` | no | Doc ids the TEP makes stale once accepted. |

A reconcile pass collects `glossary` into the glossary and fixes or removes the `makes_stale` docs. If two reconcile passes find neither field used by any TEP, delete both from `#TEP`.

A TEP superseded after acceptance keeps its `check`; one superseded as a draft never had one, so the schema requires `check` only while `accepted`.

Keep the front matter queryable: ISO dates (`YYYY-MM-DD`), one type per field, lists for anything that repeats. Front matter exports to JSON, so DuckDB can query every TEP at once:

```sh
for f in docs/teps/*.md; do yq --front-matter=extract -o=json -I=0 . "$f"; done > /tmp/teps.jsonl
duckdb -c "
  SELECT id, status, title,
         len(coalesce(occurrences, [])) AS occurrences,
         list_min([o.date FOR o IN occurrences]) AS first_seen,
         list_max([o.date FOR o IN occurrences]) AS last_seen
  FROM read_json_auto('/tmp/teps.jsonl', union_by_name = true)
  ORDER BY occurrences DESC, id"
```

## Lifecycle

```text
draft ──> proposed ──> accepted ──> superseded
  │          │
  ├──────────┴──> rejected | withdrawn
  └──> shelved ──> draft
```

| Status | Means | To enter it |
| :--- | :--- | :--- |
| `active` | Living entrypoint (e.g. `TEP-0`), not a one-time proposal. | Maintained continuously as a routing map. |
| `draft` | Filed. Collecting occurrences. | File it. |
| `proposed` | Asking for a decision. | The text says what changes and passes the minimalism test. |
| `accepted` | Decided; work may start. | `check` is named, and a run of it **fails** on `main` (link the red run in `evidence`). The work is done when the same check passes in a gate (link the green run). |
| `shelved` | Decided not now. Recorded so it isn't proposed again from scratch. | A line saying why, and what evidence would revive it. |
| `rejected` | Decided against. | A line saying why. |
| `withdrawn` | The author dropped it. | — |
| `superseded` | Replaced. | `superseded_by` names the replacement. |

A `shelved` or `rejected` TEP can come back to `draft` when new occurrences arrive. A draft nobody touches is simply not now; it needs no status of its own.

## Evidence and statistics

Evidence accumulates in the TEP itself, so the idea and its record travel together.

- **Occurrences** are appended, never edited: one entry per observation, with a date and a link (PR, issue, CI run, review note). An occurrence from a lower step is linked, not copied.
- **Measurements** (timings, counts, rates) go in the body's Motivation, each with the command that produced it, so anyone can re-run it. Occurrences say a problem was seen again; measurements say how big it is.
- **Statistics are derived, not stored**: the count of occurrences, the first and last dates, and the rate between them come from the list. A stored count would drift.
- **`evidence`** holds the proof of each promotion: the red run, the green run, the PR, any benchmark.

## Promotion through a check that fails first

A TEP is promoted past `proposed` only by naming a check (a test, lint, schema or gate) and showing it fail on `main`. The same check passing in a gate shows the work is done. A TEP whose effect can't be checked is not accepted: rewrite it until it can be, or reject it. This is tau's red-green rule (see `guide-model-to-ship`) applied to process.

## The minimalism test

Every piece of process must earn its place. A TEP passes only if it answers yes to all three:

1. **Value:** does it name an observed failure, an occurrence, or a measured cost it removes?
2. **No added steps:** does it leave routine work with no extra step, or remove at least as many steps as it adds?
3. **Removable:** does it say what to delete if its check never catches anything?

A TEP that adds a step to everyday work without paying for it fails the test, however good the idea.

## Numbering

- **New TEPs** are filed as canonical GitHub issues in the owning repository via `tau issue create owner/repo --kind tep --title "TEP: ..." --body-file tep.md` (see `docs/guides/git-and-github.md#issue-filing`) and are identified by their issue number (`TEP #n`, or `owner/repo#n` across repositories). Do not open a PR to add a new file under `docs/teps/`.
- **Legacy TEPs** filed before [TEP #375](https://github.com/e0da/tau/issues/375) live in `docs/teps/N-slug.md` (unpadded integer, no leading zeros), with id `tep-N`, until the historical cutover ([#385](https://github.com/e0da/tau/issues/385)) completes. If filenames need numeric sorting, that is a tooling concern, not part of the id. Numbers are never reused, even for a rejected or withdrawn TEP.
- `tep-11` is this process. Changing the process is a new TEP that supersedes it, or an edit to this one while it is `draft`.
- An overlay files TEPs of the same kind in its own repo. How names stay distinct across an overlay chain is the overlay TEP's to define.

## TEPs and ADRs

A TEP is an idea under evidence; an ADR is a decision. They link both ways through `depends_on`:

- An accepted TEP whose decision is expensive to reverse produces an ADR. The ADR's `depends_on` names the TEP. The TEP stays the record of the evidence; the ADR is the short record of the decision.
- An ADR never needs a TEP: a decision made directly is recorded directly.
- A TEP that reverses an ADR becomes, once accepted, an ADR that supersedes the old one.

## Rationale

- **A low bar** keeps ideas out of the critical path: filing costs a paragraph, so nobody stops their work to argue one.
- **Occurrences in the doc** turn "I think this keeps happening" into a count anyone can read, without a separate tracker.
- **A failing check first** keeps the process honest: a TEP that can't fail can't be shown to work.
- **The minimalism test** stops the proposal channel from becoming the place process grows unchecked.
