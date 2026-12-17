---
id: adr-0000
kind: adr
status: proposed
title: The ADR Standard
applies_to: repo
depends_on:
  - standard-formats
---

# ADR-0000: The ADR Standard

> Terms updated by TEP-0003 (#209): `docs/adr/` → `docs/adrs/`.

## Decision

An **ADR** (Architecture Decision Record) records a decision that is expensive to undo or to violate, with just enough context to keep it. Every other ADR follows this standard and may cite it. A cheaper idea, or one that still needs evidence, is a TEP (TEP-0000) instead.

### When to write one

Write an ADR when a decision binds future work and reversing it would cost a migration, a rewrite, or broken callers. Don't write one for a choice that a later PR can change freely.

### Format

**New ADRs** are filed as canonical GitHub issues in the owning repository via `tau issue create owner/repo --kind adr --title "ADR: ..." --body-file adr.md` (see `docs/guides/git-and-github.md#issue-filing`) and are identified by their issue number (`ADR #n`, or `owner/repo#n` across repositories). Do not open a PR to add a new file under `docs/adrs/`. Start the body with a `**Status:** proposed` line; an issue-backed ADR records its status (the values below) in that line, where a legacy ADR uses front matter.

**Legacy ADRs** filed before [TEP #375](https://github.com/e0da/tau/issues/375) live in `docs/adrs/NNNN-slug.md`, with front matter validated by `#ADR` in `schemas/doc-frontmatter.cue`, until the historical cutover ([#385](https://github.com/e0da/tau/issues/385)) completes:

| Field | Required | Meaning |
| :--- | :--- | :--- |
| `id` | yes | `adr-NNNN`. |
| `kind` | yes | `adr`. |
| `status` | yes | `proposed`, `accepted`, `deprecated` or `superseded`. |
| `title` | yes | The decision, stated as a fact. |
| `depends_on` | no | Docs it builds on, including the TEP it came from. |
| `supersedes` | no | ADRs it replaces. |
| `superseded_by` | when `superseded` | The ADR that replaced it. |
| `applies_to`, `evidence` | no | As for every governed doc. |

The body has a `# ADR-NNNN: Title` heading, then:

1. **Decision** (required): what is decided, in rules a reviewer can check.
2. **Rationale** or **Alternatives rejected**: why, and what else was weighed.
3. **Consequences**: what this makes easier and harder.
4. **Revisit when** (optional): the condition that would reopen it.

Keep it short. Evidence and long argument belong in the TEP the ADR came from.

### Lifecycle

`proposed` → `accepted` → `deprecated` or `superseded`. An accepted ADR's decision changes only through a new ADR that supersedes it; fixing wording or links is an ordinary edit.

### Numbering

New ADRs take their GitHub issue number (`ADR #n`). Legacy file-backed ADRs use four digits, never reused (`adr-0000` is this standard).

## Rationale

The existing ADRs already share most of this shape; writing it down lets the docs check enforce it and gives TEP-0000 a fixed point to promote into.

## Consequences

- The docs check rejects an ADR whose front matter doesn't match `#ADR`.
- A superseded ADR must name its successor.
