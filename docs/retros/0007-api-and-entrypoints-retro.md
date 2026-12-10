---
id: retro-0007-api-and-entrypoints
kind: retro
status: active
title: Resource-Oriented API & Declarative Entrypoints Retrospective
applies_to: repo
depends_on:
  - adr-0003
  - standard-api-and-entrypoints
  - workflow-model-to-ship
---

# Retro 0007: Resource-Oriented API (`app/`), Declarative Entrypoints & Corrective Actions

> Terms updated by TEP-0003 (#209): hill-climb → corrective action.

> Terms updated by TEP-0004: `entrypoints/` → `driving/`, `adapters/` → `driven/`.

## What Worked

- Attacking the premise with external evidence (`py/pyproject.toml` + `tau.driving.cli`) immediately exposed the structural root cause: the 4-layer `import-linter` config left `driving/` as the only layer above `driven/`, forcing orchestration into CLIs.
- Landed a 3-layer stack (#56, #57, #58 via Stack #59) closing #55: added `docs/standards/api-and-entrypoints.md`, the Standard API Verb Vocabulary in `GLOSSARY.md`, `tau.app.chatgpt.{auth,conversation}`, `tau.app.{repo,docs,ci,pr,release}`, and the `import-linter` gate forbidding `tau.driving -> tau.driven`.
- Independent cold Two-Axis Reviews verified all three layers (including delta re-reviews after namespace nesting and comment cleanup) with zero blockers.

## Misses Converted into Durable Gates (Corrective Actions)

| Miss | Scope | Durable Gate / Follow-Up |
| :--- | :--- | :--- |
| Entrypoints (`chatgpt_export.py`, `cli.py`) absorbed multi-adapter orchestration and I/O | `cross-runtime` | Added `app/` layer + `docs/standards/api-and-entrypoints.md` + `import-linter` contract forbidding direct `tau.driving -> tau.driven` (#56–#58) |
| Initial `api-and-entrypoints.md` omitted flat vs. nested namespace rules | `repo` | Added explicit 2-level max namespace grouping & nesting rules to `docs/standards/api-and-entrypoints.md` and nested `tau.app.chatgpt.*` (#56–#57) |
| Added a non-load-bearing inline comment in `test_chatgpt_adapters_cli.py` | `repo` | Removed comment (#57) and added **Load-bearing comments only** Hard Guardrail to `AGENTS.md` (#56) |
| Used raw `git checkout -b` + `gh pr create` instead of `gh stack init` / `gh stack submit` initially | `repo` | Adopted and linked via `gh stack init` + `gh stack link` (Stack #59); used `gh stack` for all subsequent rebases/pushes |
| Non-blocking review Notes/nits lacked a standardized harvestable format and routing rule | `cross-runtime` | Filed #61 (`docs(workflow): standardize harvestable review notes/nits format, routing, and batch triage`) |

## Queued Follow-Ups

1. **#61:** Standardize machine-queryable Note/Nit format, routing rules (PR comment vs. existing issue vs. new issue), and batch harvesting/triage workflow.
2. **Optional `chatgpt-export` / `tau.app` polish:** Sync 1-line API path in `docs/specs/chatgpt-export.md`, add direct fake-evaluator unit tests for `chatgpt.conversation.export` / `AmbiguousMatchError`, and consider moving `DocsResult` to `tau.contracts` if another surface consumes it.
