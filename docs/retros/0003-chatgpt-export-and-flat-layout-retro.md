---
id: retro-0003-chatgpt-export-flat-layout
kind: retro
status: active
title: ChatGPT Export & Flat Layout Retrospective
applies_to: repo
depends_on:
  - adr-0003
  - spec-chatgpt-export
  - workflow-model-to-ship
---

# Retro 0003: `chatgpt-export` Build & Flat `py/tau/` Pivot

> Terms updated by TEP-0003 (#209): hill-climb → corrective action, archetype → package kind, receipts → evidence.

> Terms updated by TEP-0004: `entrypoints/` → `driving/`, `adapters/` → `driven/`.

## What Worked

- `/grill-me` converged cleanly on CDP over system Chrome (zero bundled browser), immutable atomic bundles, and loss-aware resource inventory.
- Cold independent Two-Axis Reviews caught 5 real bugs across two passes (`--sdist` repo-root resolution, OAuth poll redirect loop, Chrome/CDP startup cleanup, weak `location.origin.includes('chatgpt.com')` hostname check, and per-frame `recv` timeout reset in `CdpClient.call`).
- `gh stack` + `wt` + `lefthook` made prefix-merging (#25–#26) and downstack fixes fast and repeatable.

## Misses Converted into Durable Gates (Corrective Actions)

| Miss | Scope | Durable Gate Landed |
| :--- | :--- | :--- |
| Edited canonical `~/src/tau` on `main` without `wt` or `gh stack` | `repo` | Promoted worktree + stack-first delivery into `AGENTS.md` Hard Guardrails + `no-commit-main` pre-commit hook in `lefthook.yml` (#25) |
| No rule for Draft → Ready for Review transition | `repo` | Added 3-gate **Draft → Ready for Review** rule in `docs/workflows/git-and-github.md` (#25) |
| Manual string concatenation for Ruby Homebrew formula | `repo` | Extracted standalone `*.rb.tmpl` files (`driven/templates.py`) + canonized standalone template standard in `docs/standards/formats.md` + linked from `AGENTS.md` (#26, #36) |
| URL substring check (`cdp.py`) escaped local lint and failed CodeQL | `py` | Replaced with `urlparse(url).hostname` + enabled Ruff `"S"` (`flake8-bandit`) in `py/pyproject.toml` (#37–#38) |
| Smuggled multi-package `packages/<project>/src/<project>/` layout | `repo` | Amended `ADR-0003`, `AGENTS.md`, `py/AGENTS.md` to flat runtime-native `py/tau/{domain,contracts,adapters,entrypoints}/` (#36–#39) |
| Ignored `tau-core` (`Env`) & `tool` package kind; parsed raw JSON in `domain/` | `py` | Reused `tau_core.adapters.env`, moved trust-boundary JSON parsing to `driven/chatgpt_parse.py`, ports/errors to `contracts/chatgpt.py`, added `--json` + `docs/specs/chatgpt-export.md` (#36–#39) |
| Went idle after `gh stack submit` while #37 CI was failing (`tau-gov` missing from root dev deps) | `repo` | Added `tau-gov` to `[dependency-groups] dev` (#37) + added post-submit `gh pr checks --watch` rule in `docs/workflows/git-and-github.md` (#41) |
| Marked PRs Ready for Review before PR descriptions and real cold review | `repo` | Reverted to Draft, filled the template's evidence, ran cold reviewer, fixed 2 blockers (`30fd733`), verified 4/4 CI green before marking Ready |
| Declared session ready for handoff with retro & follow-ups only in chat transcript | `repo` | Added **Closed-Loop Retro & Handoff** rule in `docs/workflows/model-to-ship.md` requiring persisted `docs/retros/` + `docs/INDEX.md` before handoff |

## Next Follow-Ups (Queued for Next Session After Stack #40 Merges)

1. **`refactor/release-build-cli`:** Support flat `py/tau/` in `tau-gov release build` + shrink `.github/workflows/release.yml` to a single `mise run release:build` call.
2. **`fix/chatgpt-review-notes`:** Zero-match `--search` → exit `1` (`ValueError`), remove dead `system` branch in `_is_visible_message`, align `ConversationNode` → `MessageNode` in `docs/specs/chatgpt-export.md`.
3. **`chore/tau-gov-hygiene`:** Add `slots=True` to the 5 remaining frozen dataclasses in `tau-gov` (`release.py`, `docs.py`, `ci_stats.py`) + filter PEP 508 `marker` fields in `tau_gov.domain.homebrew`.
