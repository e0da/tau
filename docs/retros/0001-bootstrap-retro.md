---
id: retro-0001-bootstrap
kind: retro
status: active
title: Tau Monorepo Bootstrap Retrospective (Phases 0–7)
applies_to: repo
depends_on:
  - adr-0001
  - adr-0002
  - adr-0003
---

# Retro 0001: Tau Monorepo Bootstrap (Phases 0–7)

> Terms updated by TEP-0003 (#209): hill-climb → corrective action, review receipt → review, private overlay → overlay, kept private.
> Amended 2026-12-09: overlay and private names redacted to keep tau's one-way visibility (ADR-0001 rule 1). The original text is in git history before PR #135; nothing redacted was sensitive.

> Terms updated by TEP-0004: contract tests → conformance suites.

**Window:** `2026-12-06T11:21` → `2026-12-06T18:58` (-07:00)

## Outcome & Metrics

- **11 decisions (D1–D11)** locked one at a time; **18 commits** on `main` (`cdbe031` → `e8327f8`); **16 PRs merged** by this session (`#1`–`#3`, `#5`–`#6`, `#8`–`#9`, `#11`–`#12`, `#14`–`#15`, `#18`–`#19`, `#21`–`#23`, plus `#17` in parallel).
- **14 governed docs** validated and indexed in `docs/INDEX.md`; **21 tests** at **98.76% `domain/` branch coverage**; **26 CI runs at 100.0% pass rate** (4.6s median / 5.8s max).
- **6 cold Independent Two-Axis PR Reviews** caught **3 real Blockers before merge** (cross-instance `ContextVar` leaks in `ConfigStore`/`ChannelStore`, and tag-triggered `release.yml` self-diffing against the just-pushed tag) with zero style-nitpick noise.

## What Worked

- Locking architectural decisions one at a time (D1–D11) before writing code eliminated structural churn.
- Executable gates (`mise run check` 9 parallel gates, `lefthook`, `import-linter` 4/4 contracts, `basedpyright` strict, `mise run pr:merge`) enforced invariants automatically.
- Live execution (*Prove It Works*) caught environment/OS boundary bugs immediately (`mise exec -- gitleaks`, `NO_COLOR=1` on `gh api`, macOS 104-byte `AF_UNIX` path limit).

## Friction-Window Recurrences (≥2 Occurrences)

1. **Architecture-drift shortcuts under speed pressure (3×):** Started with `scripts/docs_gov.py`, inline bash/Python in `ci.yml`, and prose-only retro remediation before walking the corrective-action ladder top-down.
2. **Pre-merge momentum skipping checks (3×):** Offered merge before independent review and CodeQL completion on Stack #7; left `README.md` stale on PR #23. *(Mitigated by executable `mise run pr:merge`.)*
3. **Untested `adapters/` & `entrypoints/` seams (3×):** High coverage on `domain/` (98.76%) while `gh_pr.py`, `git_release.py`, and `cli.py` lacked unit tests.
4. **Deferred tooling optimizations (2×):** Diff-scoped `mutmut` on `domain/` and local artifact caching for `mise run ci:stats` (currently ~35s for 26 sequential artifact downloads).

## Misses Converted into Durable Gates (Corrective Actions)

| Miss | Scope | Durable Gate Landed |
| :--- | :--- | :--- |
| Offered merge without independent review | `repo` | Executable `mise run pr:merge <pr>` verifying an independent review in PR comments/reviews |
| Reached for `scripts/` outside `py/` workspace | `repo` | Replaced with `py/packages/tau-gov/` + hexagonal `import-linter` contracts |
| Inline bash/Python telemetry in `ci.yml` | `repo` | Moved to `tau-gov ci emit` + added *Semantic DRY* principle |
| Inconsistent `override_env` vs `scope` verb | `cross-runtime` | Standardized `scope(...)` across `env`/`config`/`channels`/`telemetry` + `GLOSSARY.md` |
| `gh stack merge` exit 2 on single-PR branch | `repo` | Single-PR `gh pr merge --squash --delete-branch` fallback in `gh_pr.py` |
| Background `[[post-start]]` worktree race | `repo` | Switched `.config/wt.toml` bootstrap pipeline to synchronous `[[pre-start]]` |

## Independent Post-Bootstrap Follow-Ups

1. Add unit tests and conformance suites for `tau-gov` adapters (`gh_pr.py` checking `stderr` on exit 2, `git_release.py`) + shared `gh_cli.py` helper + minor/major rollup tag lookups in `release:plan`.
2. Cache downloaded CI telemetry artifacts in `.tau-cache/` by artifact ID so `mise run ci:stats` runs in <1s.
3. Add declarative `schemas/registry.cue` for `schemas:export` and wire diff-scoped `mutmut` on `domain/`.
4. Tag `tau-gov/v0.1.0` & `tau-core/v0.1.0` so an overlay can consume them by tag. [redacted 2026-12-09: overlay repo name, ADR-0001 rule 1]
