---
id: spec-config-surface
kind: spec
status: active
title: Semantic Typed Config Product Surface Specification
applies_to: py
depends_on:
  - adr-0003
  - model-0004-config-precedence
evidence:
  - docs/specs/config-surface.feature
---

# Spec: Semantic Typed Config Product Surface

Provides a single shared, synchronous, typed, contextual configuration surface (`from tau.adapters.config import config`) backed by `ConfigStore` (`py/tau/domain/config.py`) and `TauConfig` (`py/tau/contracts/config.py`).

- **Strict 5-tier precedence:** `Context scope > CLI/consumer overrides > Env > TOML file > Defaults`.
- **Two-wall import fencing:** `os → tau.adapters.env → tau.adapters.config → consumers` (enforced by `import-linter`).
- **Pull-Sync, Push-Async:** All reads (`config.get(path)`) are synchronous and `asyncio.Task`-isolated via `ContextVar`; live reloads push updated snapshots and notify subscribers.

## Executable BDD Specification

Executable Gherkin scenarios live in [config-surface.feature](config-surface.feature) and execute via `pytest-bdd` (`py/tests/test_config_bdd.py`) in `mise run test`.
