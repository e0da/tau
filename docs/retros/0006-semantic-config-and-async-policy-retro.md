---
id: retro-0006-semantic-config-and-async-policy
kind: retro
status: active
title: Semantic Typed Config Surface, Async Policy, and Hermetic Test Gates Retrospective
applies_to: repo
depends_on:
  - adr-0003
  - model-0004-config-precedence
  - spec-config-surface
  - workflow-pr-review
  - workflow-worktrees
---

# Retro 0006: Semantic Typed Config Surface, Async Policy & Hermetic Test Gates

> Terms updated by TEP-0003 (#209): hill-climb → corrective action, review receipt → review.

> Terms updated by TEP-0004: `entrypoints/` → `driving/`, `adapters/` → `driven/`.

## Misses Converted into Durable Gates (Corrective Actions)

| Miss | Scope | Durable Gate Landed |
| :--- | :--- | :--- |
| First config extraction (`#50`) exposed env-shaped keys (`xdg.data_home`, `ci.github.*`) instead of a caller-facing semantic product surface | `py` | Enforced two-wall `import-linter` fence (`os → tau.driven.env → tau.driven.config` in `#50`), codified *Pull-Sync, Push-Async* + *Sans-IO Sync `domain/`* in `adr-0003` and `model-0004-config-precedence` (`#51`), and delivered `@overload` dotted-path `TauConfig` with lazy derived resolvers and `config-surface.feature` BDD specs (`#52`) |
| Eager TOML disk IO at module import time (`#52` v1) caused malformed `~/.config/tau/config.toml` to crash before `--help` / CLI error boundaries or `pytest` collection | `py` | Replaced eager import-time load with `_LazyTomlLayer` (zero disk IO on import, cached steady-state reads, fail loud with `TOMLDecodeError` on first read) and pinned behavior with a black-box subprocess test (`#52`) |
| Test suite leaked host `~/.config/tau/config.toml` (`#52` v1) and host env vars (`CHATGPT_EXPORT_OUT` in `#52` v2; `_CI_ENV_KEYS` left unisolated in `conftest.py`) | `py` | Added `autouse` isolation in `py/tests/conftest.py` and exported canonical `MANAGED_ENV_KEYS` from `tau.driven.config` so every managed env var (XDG, app, and all 7 CI keys) is automatically cleared across all tests |
| PR #53 omitted explicit Red→Green failure evidence and carried a stale test count after downstack PR #52 amends; the review comment's header tripped `RECEIPT_MARKERS` on `mise run pr:ready` | `repo` | Extended `tau.driven.gh_pr.evaluate_pr_merge_payload` to require a `Verification` section in non-empty PR bodies and accept the review comment's header alongside `Two-Axis PR Review` |
| Repeated per-worktree file-access prompts in `agy` when creating worktrees under `~/src/agents/tau.*`, plus stale `--all-packages` flag in `worktrees.md` | `repo` | Synced `docs/workflows/worktrees.md` with `.config/wt.toml` and documented `agy --add-dir ~/src/agents` (`/add-dir ~/src/agents`) |

## Queue Notes

- **Model ID numbering update:** Retro 0005 Tier 1 item #4 reserved `docs/models/0004-ci-dag.md`, which is now occupied by `docs/models/0004-config-precedence.md`; use `docs/models/0005-ci-dag.md` when implementing the CI DAG model.
- **Follow-on gate idea:** Consider adding a repo-wide import-safety smoke test verifying `import tau.*` performs zero disk/network IO and `--help` exits cleanly under poisoned `XDG_CONFIG_HOME` / `HOME`.
