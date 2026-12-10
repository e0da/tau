---
id: spec-chatgpt-export
kind: spec
status: active
title: ChatGPT Export Tool Specification
applies_to: py
depends_on:
  - adr-0001
  - adr-0002
  - adr-0003
  - model-0003-chatgpt-export
evidence:
  - docs/specs/chatgpt-export.feature
---

# Spec: `chatgpt-export` (`tool` Package Kind)

> Terms updated by TEP-0003 (#209): archetype → package kind.

## Outcome

A standalone, loss-aware ChatGPT conversation exporter in `py/tau/` distributed via `e0da/homebrew-tap` with zero bundled browser binary.

## Architecture & Boundaries

- **Contracts (`py/tau/contracts/chatgpt.py`):** Frozen dataclass models (`ConversationNode`, `Conversation`, `ResourceRef`, `ResourceRecord`, `Manifest`), ports (`PageEvaluator` Protocol), and errors (`AuthRequiredError`, `CdpError`).
- **Domain (`py/tau/domain/chatgpt.py`):** One pure deep module for URL/ID parsing (rejecting public `/share/` links), active-branch DAG linearization with cycle & dangling-parent detection, chronological Markdown rendering, immutable bundle naming (`<YYYY-MM-DD>-<slug>-<short-id>`), and manifest assembly. Zero IO, zero raw JSON dict-walking.
- **Adapters (`py/tau/adapters/`):**
  - Trust-boundary JSON parser (`chatgpt_parse.py`) converting raw `/backend-api/conversation/<id>` payloads into strict `Conversation` domain models once at the edge.
  - System Chrome/Chromium CDP launcher & WebSocket client (`cdp.py`), authenticated session & resource downloader (`chatgpt_cdp.py`), and atomic temp-dir bundler (`chatgpt_bundle.py`).
  - Uses `tau.adapters.config.config` (`TauConfig`, backed by `ConfigStore`) for `chatgpt.out_dir` and `chatgpt.profile_dir`.
- **Entrypoint (`py/tau/entrypoints/chatgpt_export.py`):** Thin CLI (`login`, `list`, `export`, `bundle`) with `--json` structured output, library-first API, and distinct exit codes (`0` ok, `1` error, `2` ambiguous selection, `3` auth required).

## Executable BDD Specification

Executable Gherkin scenarios live in [chatgpt-export.feature](chatgpt-export.feature) and execute via `pytest-bdd` (`py/tests/test_chatgpt_bdd.py`) in `mise run test`.
