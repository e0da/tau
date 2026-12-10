---
id: retro-0005-flat-py-tau-and-release-build
kind: retro
status: active
title: Flat py/tau Fold, Executable Model+BDD Chain, and Release Build Retrospective
applies_to: repo
depends_on:
  - adr-0003
  - model-0002-release-pipeline
  - model-0003-chatgpt-export
  - spec-release-build
  - spec-chatgpt-export
  - workflow-model-to-ship
  - workflow-pr-review
---

# Retro 0005: Flat `py/tau/`, Executable Model+BDD Chain & `release:build`

> Terms updated by TEP-0003 (#209): hill-climb → corrective action, private overlay → overlay, kept private, `tau ci stats` → `tau ci telemetry list`.
> Amended 2026-12-09: overlay and private names redacted to keep tau's one-way visibility (ADR-0001 rule 1). The original text is in git history before PR #135; nothing redacted was sensitive.

## Misses Converted into Durable Gates (Corrective Actions)

| Miss | Scope | Durable Gate Landed |
| :--- | :--- | :--- |
| Planned dual-layout `py/packages/` + editable-dep Homebrew workarounds instead of eliminating `py/packages/` | `repo` | Promoted **No half-measures** into `AGENTS.md` Hard Guardrails; deleted `py/packages/` and `[tool.uv.workspace]`; folded `tau-core` & `tau-gov` into flat `py/tau/`, renamed CLI to `tau`, and synced `GLOSSARY.md` (#43–#44) |
| Skipped formal mathematical modeling and BDD specs, then initially faked BDD as prose `**Given**/**When**/**Then**` Markdown strings | `repo` | Added `pytest-bdd` (`uv add --dev pytest-bdd`), real executable Gherkin `.feature` files (`docs/specs/*.feature`), Z3 proofs for all 3 models (`test_*_model.py`), non-orphan `.feature` check in `test_chatgpt_bdd.py`, wired `model:check` into `mise run check`, and enforced executable `evidence:` paths (`test_*_model.py` for models, `.feature` + `model-*` `depends_on` for specs) in `tau.domain.docs.validate_graph` (#43–#45) |
| Left `tau-gov ci emit` in `.github/workflows/ci.yml` after renaming CLI to `tau` | `repo` | Caught by post-submit `gh pr checks --watch`; updated `.github/workflows/ci.yml` to `tau ci emit` (#44) |
| Marked PRs Ready for Review and offered merge with empty PR bodies from `gh stack submit --auto` and stale pre-amend reviews | `repo` | Updated `docs/workflows/pr-review.md` (must inspect live PR body, all comments, and diff changes since last review; stamp `headRefOid`); added executable `tau pr merge` and `tau pr ready` (`mise run pr:ready`) checking non-empty/non-null PR body, fresh `headRefOid`, unambiguous `PASS` verdict, and green CI via `tau.adapters.env` (#43–#44) |
| Wrote vacuous `P ∧ ¬P` Z3 proofs, misaligned BDD fixture (omitted claimed branch/attachment), and greedy `_VERDICT_RE` (`[^\n]*`) on first draft | `repo` | Caught by Cold Independent Two-Axis Review and fixed downstack before merge (#43–#44); codified mandatory `UNSAT` + seeded-bug `SAT` counterexample rule in `docs/standards/testing-and-ci.md` |
| Flat `py/tau/` fold left `os` imported directly in `gh_telemetry.py`, leaked `httpx`/`websockets` into `chatgpt_export.py`, and let adapters import `tau.adapters.env` directly instead of consuming typed `Config` | `py` | Added `tau.adapters.config` (`load_config`, `subprocess_env`), migrated `cdp.py`, `gh_pr.py`, and `gh_telemetry.py` off `tau.adapters.env`, wrapped `httpx`/`websockets` errors in `cdp.py`, and enforced **6 `import-linter` contracts** including the two-wall env boundary (`os → tau.adapters.env → tau.adapters.config`), sole `cdp` network driver, and `entrypoints` independence |
| Read truncated `transcript.jsonl` instead of `transcript_full.jsonl` when auditing prior session requirements | `repo` | Extracted and audited 100% of all 5 past `tau` transcripts (`tau-bootstrap`, `tau-chatgpt-export-v1`, `homebrew-tap`, `markdownlint-md025`, `aihero-pstack`); persisted the complete prioritized recovery queue below |
| Layered fixups into top-of-stack PR #47 instead of amending unmerged downstack layers (#43–#44) in place | `repo` | Added **Fix downstack, never paper over** rule to `docs/workflows/git-and-github.md` (`#43`) and rebuilt Stack #46 cleanly so every layer is correct on its first commit with zero top-of-stack fixup churn |

## Prioritized Corrective-Action Queue for Subsequent Sessions

### Tier 1 — Missing Executable Gates & Core `tau-bootstrap` Requirements
1. **`feat/mutation-testing`:** Install `mutmut` (`uv --directory py add --dev mutmut`), add `mise run mutate` (diff-scoped on PRs, full sweep nightly on `tau.domain`) with Red→Green weak-assertion proof.
2. **`feat/ast-grep-gates`:** Install `ast-grep` (`mise use ast-grep`); add cross-language rules banning bare `except` in `domain/`, silent `pass`, nested feature flags, raw `os.environ` outside `tau/adapters/env.py`, URL substring checks (`"..." in url` / `.includes(...)`), and wire `mise run deprecations:audit`.
3. **`feat/tiered-rollups-and-prerelease`:** Wire `since_minor` / `since_major` rollup tag lookups in `git_release.py` / `release_build.py` / `cli.py`, and support pre-release SemVer (`-pre.N`, `-alpha.N`, `-beta.N`) with Z3 proofs in `model-0002-release-pipeline`.
4. **`feat/ci-model-and-dag`:** Add `docs/models/0004-ci-dag.md` + Z3 cache-soundness proof, affected-only PR CI routing, `cache_hit` / `affected_packages` telemetry fields, `.tau-cache/` caching in `tau ci telemetry list` (<1s), and declarative `schemas/registry.cue` (Rule of 3 already hit in `mise.toml`).
5. **`feat/conformance-and-audits`:** Add `docs/standards/runtime-matrix.md`, `schemas/conformance/` golden fixtures, `tau flags audit` (`owner` + `review_after` / `permanent: true` on `schemas/channels.cue`), plus `griffe` API diffing, `syrupy`, `jscpd`, and `pip-audit` / `osv-scanner` on merge-to-main.

### Tier 2 — `chatgpt-export`, Hygiene, Homebrew Tap & Ecosystem
6. **`fix/chatgpt-export-parity`:** Restore contract-local `manifest.json` CUE schema, adopt `ConfigStore` + `scope(...)`, fix review notes (zero-match `--search` → exit `1`, remove dead `system` branch in `_is_visible_message`, align `ConversationNode` → `MessageNode`), verify live against Chrome CDP, then update `~/.agents/skills/chatgpt-export/SKILL.md`.
7. **`chore/tau-hygiene`:** Add `slots=True` to remaining frozen dataclasses (`release.py`, `ci_stats.py`), filter PEP 508 `marker` fields in `tau.domain.homebrew`, extract shared `gh_cli.py` helper + unit tests for `git_release.py` / `cli.py`, and inspect the missed comment on merged PR #25.
8. **`feat/homebrew-tap-rollout`:** Incremental `e0da/homebrew-tap` rollout (minimal `README.md` → manual `brew install e0da/tap/chatgpt-export` verification → automated formula & composable meta-bundle publishing from `release.yml`).
9. **Overlay and actions:** [redacted 2026-12-09: branch name naming the overlay, ADR-0001 rule 1] Tag `tau/v0.1.0` so an overlay can consume it by tag [redacted 2026-12-09: overlay repo, its tap and its secrets and tooling details, ADR-0001 rule 1], and move shared GitHub workflows to `e0da/actions`.

### Explicitly Rejected / Deferred (Do Not Build Speculatively)
- **Rejected:** `e0da/agency`, `mattpocock/skills`, and `poteto/pstack`.
- **JIT Only:** `docs/standards/service-runtime.md` (on first `service`), non-Python workspaces (`ex/`, `rs/`, `js/`, `sh/`), contextual `Brewfile`s, Stage 2 R2 telemetry sink [redacted 2026-12-09: private host name, ADR-0001 rule 1], and opportunistic legacy repo migration [redacted 2026-12-09: private repo list, ADR-0001 rule 1].
