---
id: spec-deck
kind: spec
status: active
title: Decision Deck CLI Walking Skeleton Specification
applies_to: py
depends_on:
  - model-0004-config-precedence
evidence:
  - docs/specs/deck.feature
---

# Spec: Decision Deck (`tau deck`)

`tau deck` provides a file-backed decision deck (`deck.jsonl`) paired with an append-only event ledger (`ledger.jsonl`) and optional overlay policy rules (`--policy <path>`). It lets operators and agents list active cards, answer open or preparing cards with ledger-first durability, batch-validate an entire deck in one pass, and add cards through pre-card policy gates.

## Precedent

| Pattern | Source | Applied Here |
| --- | --- | --- |
| Walking Skeleton | Alistair Cockburn, *Crystal Clear* | File-backed JSONL + CLI vertical slice (`list`, `answer`, `validate`, `add`) before UI layers. |
| Append-only event log | Jay Kreps, *The Log* | Sibling `ledger.jsonl` records `card.sent`, `card.answered`, `policy.settled`, and `card.refused` alongside existing dotted event types. |
| Atomic file replacement | POSIX `rename(2)` / `Path.replace` | `deck.jsonl` writes go to a sibling temporary file and replace atomically after ledger append succeeds. |
| Policy-as-data | OPA / TEP-2 overlay model | Base `tau` ships empty generic policy defaults; overlays supply `forbidden_kinds`, `policy_rules`, and `required_evidence` via `--policy`. |

## Architecture

| Layer | Module(s) | Responsibility |
| --- | --- | --- |
| Schema | `schemas/deck.cue` | Closed CUE definitions for `#Card`, `#LedgerEvent`, `#PolicyRule`, and `#DeckPolicy`. |
| Contracts | `tau.contracts.deck` | Immutable dataclasses (`Card`, `CardState`, `CardAnswer`, `PolicyRule`, `DeckPolicy`, `ValidationIssue`, `DeckError`, `AddOutcome`) and `DeckStore` protocol. |
| Domain | `tau.domain.deck` | Pure zero-I/O parsing, single-pass batch validation, policy evaluation, answer state transition, filtering, and table/JSON rendering. |
| Adapters | `tau.adapters.deck_fs` | Atomic `deck.jsonl` + append-only `ledger.jsonl` filesystem store and JSON/TOML policy loader. |
| App | `tau.app.deck` | Use-case orchestration for `list`, `answer`, `validate`, and `add`. |
| Entrypoints | `tau.entrypoints.cli` | Declarative `tau deck` subcommand dispatch, rendering, and exit-code mapping. |

## Data Shapes & Invariants

1. **Deck cards (`deck.jsonl`):** One JSON object per line.
   - Required non-empty string fields: `id` (unique across the deck), `kind`, `concern`, `ask`, and `state` (`open`, `preparing`, or `answered`).
   - Optional fields: `blocked_on` (`str`), `links` (`list[str]`), `evidence` (`dict[str, object] | list[str]`), `outbound` (`bool`), `answer` (`y | n | edit`), `answered_at` (ISO-8601 UTC string), `answer_note` (`str`).
   - Outbound invariant: if `outbound` is `true`, `kind` MUST be `"draft-yes"`.
2. **Event ledger (`ledger.jsonl`):** Sibling append-only JSONL file interoperable with existing dotted event types (`budget.set`, `slot.start`, `slot.end`, `slot.reconstructed`, `reconcile.proposed`, `reconcile.applied`) plus card events (`card.sent`, `card.answered`, `policy.settled`, `card.refused`).
3. **Ledger-first durability on `answer`:** `tau deck answer` appends `card.answered` to `ledger.jsonl` before atomically replacing `deck.jsonl`. If the ledger append fails, `deck.jsonl` MUST remain untouched. Answering an unknown or already-answered card fails with a non-zero exit code.
4. **Single-pass batch validation (`validate`):** `tau deck validate` inspects every line and card in one pass without short-circuiting, reporting every error (malformed JSONL, duplicate `id`, missing/empty required fields, invalid `state`, `forbidden_kinds`, `policy_rules` match, missing `required_evidence` keys, and `outbound: true` with `kind != "draft-yes"`).
5. **Pre-card policy gates on `add`:**
   - If `kind` is in `forbidden_kinds`: append `card.refused` to `ledger.jsonl`, print refusal to stderr, exit non-zero, and write no card.
   - If the candidate card matches a `policy_rules` entry: append `policy.settled` to `ledger.jsonl`, print settlement summary to stdout, exit 0, and write no card.
   - Otherwise, validate `required_evidence` and the `outbound -> draft-yes` invariant (refusing without writing on error), atomically append the card to `deck.jsonl`, and append `card.sent` to `ledger.jsonl`.
