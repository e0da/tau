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

## What Worked

- Locking architectural decisions one at a time (D1–D11) before writing code eliminated structural churn.
- Running real commands and independent cold Two-Axis Reviews caught high-severity defects before merge:
  - Module-global `ContextVar` cross-instance leaks in `ConfigStore` and `ChannelStore` (PR #14/#15).
  - Tag-triggered `release.yml` self-diffing against the just-pushed tag (PR #18/#19).
  - Non-interactive hook `PATH` (`mise exec -- gitleaks`), `gh api` ANSI color escapes (`NO_COLOR=1`), and macOS 104-byte `AF_UNIX` socket path limits.

## Misses Converted into Durable Gates (Hill-Climbed)

| Miss | Scope | Durable Gate Landed |
| :--- | :--- | :--- |
| Offered merge without independent review | `repo` | Executable `mise run pr:merge <pr>` verifying Review Receipt in PR comments/reviews |
| Reached for `scripts/` outside `py/` workspace | `repo` | Replaced with `py/packages/tau-gov/` + hexagonal `import-linter` contracts |
| Inline bash/Python telemetry in `ci.yml` | `repo` | Moved to `tau-gov ci emit` + added *Semantic DRY* principle |
| Inconsistent `override_env` vs `scope` verb | `cross-runtime` | Standardized `scope(...)` across `env`/`config`/`channels`/`telemetry` + `GLOSSARY.md` |
| `gh stack merge` exit 2 on single-PR branch | `repo` | Single-PR `gh pr merge --squash --delete-branch` fallback in `gh_pr.py` |
| Background `[[post-start]]` worktree race | `repo` | Switched `.config/wt.toml` bootstrap pipeline to synchronous `[[pre-start]]` |

## Next Follow-Ups (Post-Bootstrap)

1. Tag `tau-gov/v0.1.0` and bootstrap shadow repo `e0da/theta` consuming `tau-gov` pinned by tag + `e0da/actions`.
2. Semantic DRY backlog: `schemas/registry.cue` for `schemas:export`, shared `gh_cli.py` helper in `tau-gov`, and multi-scope minor/major tag lookups in `tau-gov release plan`.
3. Activate Elixir, Rust, JS, or `/bin/sh` workspaces just-in-time on the first real package in each substrate.
