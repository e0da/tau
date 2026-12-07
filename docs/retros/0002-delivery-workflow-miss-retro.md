---
id: retro-0002-delivery-workflow-miss
kind: retro
status: active
title: Delivery Workflow Miss Retrospective (Unbranched Edit on Main)
applies_to: repo
depends_on:
  - workflow-model-to-ship
  - workflow-git-and-github
  - workflow-worktrees
  - workflow-pr-review
---

# Retro 0002: Delivery Workflow Miss (Unbranched Edit on `main`)

## What Happened

When asked to build `chatgpt-export` after `/grill-me`, the agent wrote the entire package and shared `tau-gov` Homebrew formula generator directly into the canonical human checkout (`~/src/tau`) on `main`, skipping:

1. Isolated agent worktree creation off `~/src/agents/tau` (`wt`).
2. Planning a `gh stack` before coding and separating shared infra from new package layers.
3. Red→Green ordering, independent cold Two-Axis Review, and guarded merge.

## Root Cause

- `AGENTS.md` listed `git-and-github.md` and `worktrees.md` only as passive progressive-disclosure links rather than `Hard Guardrails`, and omitted `model-to-ship.md` and `pr-review.md`.
- `lefthook.yml` had no `pre-commit` branch guard blocking direct commits on `main`.

## Misses Converted into Durable Gates (Hill-Climbed)

| Miss | Scope | Durable Gate Landed |
| :--- | :--- | :--- |
| Agent edited canonical `~/src/tau` on `main` without `wt` or `gh stack` | `repo` | Promoted worktree + stack-first delivery + `model-to-ship.md`/`pr-review.md` into `AGENTS.md` Hard Guardrails |
| Direct commits to `main` not mechanically blocked | `repo` | Added `no-commit-main` pre-commit hook in `lefthook.yml` |
| URL substring check (`cdp.py:24`) escaped local lint and failed CodeQL in CI | `py` | Replaced with `urlparse(url).hostname` check and enabled Ruff `"S"` (`flake8-bandit`) security rules in `py/pyproject.toml` |
| Manual string concatenation used to generate Homebrew formula (`homebrew.py`) | `repo` | Refactored to `string.Template`, canonized templates-over-concatenation + substrate tool table in `docs/standards/formats.md`, and linked from `AGENTS.md` |
